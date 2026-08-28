"""The Rule Lawyer: prose rule docs → **draft** machine rules (B6.md §12, §9.7).

`rule_book/` *evaluates* structured rules; nothing else in the system turns prose into a
checkable constraint. When a doc says "turnover should stay reasonable", something has to
propose `turnover < 0.7` — or say plainly that it could not.

Three properties make "proposes, never enforces" structural rather than aspirational:

* **There is no write path into `rule_book/`.** This module imports nothing from
  `rule_book/` and never opens a file. Its only durable output is a row in
  ``fld_draft_rule``, which §3.1 gives it sole ownership of. Test 109 patches ``open`` and
  asserts no `rule_book/` target is ever seen.
* **Approval is a human act.** ``approve`` demands a named ``human_id`` *and* the exact
  ``bundle_hash`` of the bytes being approved; an approval that cannot name what it
  approved is refused (``RuleBundleMismatch``, F-17). The database refuses a second time,
  from the other side of the boundary, via ``trg_draft_rule_approval_human``.
* **Nothing is active until then.** ``active_rules`` returns ``None`` — not an empty rule
  set — when no draft has been approved, because stage 6 must be able to tell "no
  rule-lawyer stage ran" from "every rule passed".

``unquantified`` is a first-class output (§12, E-21). A rule the model could not express as
a threshold is still information for the human, so it is stored and reported. The opposite
failure — a *claimed* threshold that is not a number — is F-16, and it is refused outright:
storing `turnover < reasonable` as a rule would put an unevaluable predicate into a
rejection path.

An approved set is a different **type**, not a different status string: ``ApprovedRuleSet``
cannot be passed where a ``DraftRuleSet`` is expected, or the reverse.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence
from uuid import uuid4

from core.fields.contracts import (
    ApprovedRuleSet, DraftRule, DraftRuleSet, FieldScope, UnquantifiedRule,
)
from core.fields.errors import ApprovalRequired, RuleBundleMismatch, scrub
from core.fields.field_store import SYSTEM_ACTORS, FieldStore
from core.fields.snapshot import content_hash, fp6

CITATION = "B6.md:12"

STATUS_DRAFT = "DRAFT"
STATUS_APPROVED = "APPROVED"
STATUS_REJECTED = "REJECTED"

#: Comparison operators a drafted predicate may use. A predicate outside this shape is not
#: machine-checkable, which is exactly what ``unquantified`` is for.
OPERATORS: tuple[str, ...] = ("<=", ">=", "<", ">", "==", "!=")

#: ``metric <op> number``, with an optional unit. The number is required: F-16 is a
#: predicate that *claims* a threshold and does not carry one.
_PREDICATE = re.compile(
    r"^\s*(?P<metric>[A-Za-z_][A-Za-z0-9_.]*)\s*"
    r"(?P<op>" + "|".join(re.escape(item) for item in OPERATORS) + r")\s*"
    r"(?P<value>-?\d+(?:\.\d+)?)\s*(?P<unit>%|bps|x|days?)?\s*$"
)

#: Prose that reads like a rule: it names a metric and a direction but no number. These
#: become ``UnquantifiedRule``, never a guess.
_RULE_SHAPED = re.compile(
    r"(?i)\b(?:turnover|coverage|drawdown|sharpe|fitness|margin|correlation|"
    r"weight|exposure|neutralis|neutraliz|decay|delay|universe|should|must|"
    r"keep|limit|cap|avoid|prefer|reasonable)\b"
)

_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")

DEFAULT_CONFIDENCE = 0.5
MAX_CORPUS_LINES = 2000


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalise_predicate(text: str) -> str:
    """Canonical spelling of a predicate, so two drafts saying the same thing hash alike.

    Whitespace around the operator is the only thing collapsed. The metric name is *not*
    lowercased: `Turnover` and `turnover` may be different columns in a rule book this
    module does not own, and silently merging them would be a guess.
    """
    match = _PREDICATE.match(str(text))
    if match is None:
        return " ".join(str(text).split())
    unit = match.group("unit") or ""
    return f"{match.group('metric')} {match.group('op')} {match.group('value')}{unit}"


def is_quantified(text: str) -> bool:
    """True when the predicate carries a numeric threshold a rule engine can evaluate."""
    return _PREDICATE.match(str(text)) is not None


def threshold_of(text: str) -> float | None:
    """The predicate's number, or ``None`` when it has none."""
    match = _PREDICATE.match(str(text))
    return None if match is None else float(match.group("value"))


def bundle_hash_of(
    rules: Sequence[DraftRule],
    unquantified: Sequence[UnquantifiedRule],
    *,
    source_docs: Sequence[tuple[str, str]] = (),
    model_name: str = "",
) -> str:
    """Identity of the exact bytes a human is asked to approve (§9.7, F-17).

    Everything a reviewer would read is in the hash: the predicates, their citations and
    confidences, the unquantified findings, the source documents *with their own digests*,
    and the model that proposed it. ``status``, ``approved_by`` and ``approved_at`` are
    deliberately excluded — approving a draft must not change the hash of what was
    approved, or the record could never be checked afterwards.

    Sorting is by the tuple, so a model that emits the same rules in a different order
    produces the same draft rather than a second one (§22's uniqueness key).
    """
    return content_hash({
        "rules": sorted(
            (normalise_predicate(rule.predicate), str(rule.citation), float(rule.confidence))
            for rule in rules
        ),
        "unquantified": sorted(
            (str(item.text), str(item.citation)) for item in unquantified
        ),
        "source_docs": sorted((str(path), str(digest)) for path, digest in source_docs),
        "model_name": str(model_name or ""),
    })


def validate_proposal(proposal: Mapping[str, Any]) -> tuple[str, str, float]:
    """One model-proposed rule, checked before it can become a ``DraftRule`` (F-16).

    A proposal that names a threshold in prose — ``turnover < reasonable`` — is **refused**,
    not stored as a string. An unevaluable predicate in a rule book is worse than no rule:
    the engine either crashes at decision time or silently treats it as passing. Prose that
    *never claimed* to be quantified belongs in ``unquantified`` instead, which is why this
    function raises rather than downgrading the proposal itself.
    """
    predicate = str(proposal.get("predicate") or "").strip()
    if not predicate:
        raise ValueError("a drafted rule needs a predicate")
    if not is_quantified(predicate):
        # ``scrub`` because the predicate is model output quoting an untrusted corpus, and
        # §19 rule 3 does not make an exception for text that arrived by a friendly route:
        # whatever a refusal quotes has to be safe to log. Found while closing the §35.1
        # attempt-9 leak in ``FieldCatalogue.snapshot``; nothing observed came out here, and
        # the reason nothing did was that no test had put a credential in a predicate.
        raise ValueError(f"predicate is not machine-checkable: {scrub(predicate[:80])!r}")
    citation = str(proposal.get("citation") or "").strip()
    if not citation:
        raise ValueError(f"predicate {scrub(predicate[:40])!r} carries no citation")
    raw = proposal.get("confidence", DEFAULT_CONFIDENCE)
    try:
        confidence = float(raw)
    except (TypeError, ValueError) as failure:
        raise ValueError(f"confidence must be a number, not {type(raw).__name__}") from failure
    if not 0.0 <= confidence <= 1.0:
        raise ValueError(f"confidence {confidence} is outside [0, 1]")
    return normalise_predicate(predicate), citation, confidence


def extract(corpus_wrapped: str, *, citation: str = CITATION) -> tuple[
    tuple[DraftRule, ...], tuple[UnquantifiedRule, ...]
]:
    """The no-model reading of a wrapped corpus: split rule-shaped prose into two piles.

    This runs when no model client is configured, and it is deliberately conservative
    (§20.1's direction): a line becomes a ``DraftRule`` only when it already *is* a
    predicate. Rule-shaped prose without a number becomes an ``UnquantifiedRule`` — the
    honest answer — and everything else is ignored rather than turned into a rule nobody
    wrote.

    The corpus arrives wrapped, so the fence lines are skipped; they are the envelope, not
    content. Extraction is pure and order-preserving, so the same corpus always yields the
    same ``bundle_hash``.
    """
    rules: list[DraftRule] = []
    unquantified: list[UnquantifiedRule] = []
    seen: set[str] = set()
    for line in str(corpus_wrapped).splitlines()[:MAX_CORPUS_LINES]:
        text = line.strip().lstrip("-*• ").strip()
        if not text or text.startswith(("<<<", "[<<", "UNTRUSTED", "END_UNTRUSTED",
                                        "Stored text is untrusted")):
            continue
        if is_quantified(text):
            canonical = normalise_predicate(text)
            if canonical not in seen:
                seen.add(canonical)
                rules.append(DraftRule(canonical, citation, DEFAULT_CONFIDENCE))
            continue
        if _RULE_SHAPED.search(text) and text not in seen:
            seen.add(text)
            unquantified.append(UnquantifiedRule(text, citation))
    return tuple(rules), tuple(unquantified)


def _draft_payload(draft: DraftRuleSet) -> dict[str, Any]:
    """What goes into ``result_json``. Round-trips through ``draft_from_row``."""
    return {
        "draft_id": draft.draft_id,
        "source_docs": [list(pair) for pair in draft.source_docs],
        "rules": [
            {"predicate": rule.predicate, "citation": rule.citation,
             "confidence": rule.confidence} for rule in draft.rules
        ],
        "unquantified": [
            {"text": item.text, "citation": item.citation} for item in draft.unquantified
        ],
        "bundle_hash": draft.bundle_hash,
        "model_name": draft.model_name,
        "schema_version": 1,
    }


def draft_from_row(row: Mapping[str, Any]) -> DraftRuleSet:
    """Rebuild a draft from its stored row, keeping the status the database holds.

    The status is read from the ``status`` **column**, not from the JSON: the column is what
    the approval triggers protect, so trusting the payload's copy would let a rewritten blob
    claim an approval the database never granted.
    """
    payload = row.get("result_json")
    body: Mapping[str, Any] = json.loads(payload) if isinstance(payload, str) else (payload or {})
    return DraftRuleSet(
        draft_id=str(row.get("draft_id") or body.get("draft_id") or ""),
        source_docs=tuple(
            (str(pair[0]), str(pair[1])) for pair in body.get("source_docs", ()) if len(pair) == 2
        ),
        rules=tuple(
            DraftRule(str(item.get("predicate", "")), str(item.get("citation", "")),
                      float(item.get("confidence", DEFAULT_CONFIDENCE)))
            for item in body.get("rules", ())
        ),
        unquantified=tuple(
            UnquantifiedRule(str(item.get("text", "")), str(item.get("citation", "")))
            for item in body.get("unquantified", ())
        ),
        status=str(row.get("status") or STATUS_DRAFT),
        approved_by=row.get("approved_by"),
        approved_at=row.get("approved_at"),
        bundle_hash=str(row.get("bundle_hash") or body.get("bundle_hash") or ""),
        model_name=str(row.get("model_name") or body.get("model_name") or ""),
    )


def approved_from(draft: DraftRuleSet) -> ApprovedRuleSet:
    """Promote an approved draft into the type that means "approved" (§6.8).

    Refuses anything not actually approved, so the type cannot be manufactured from a
    draft by calling this function.
    """
    if draft.status != STATUS_APPROVED or not draft.approved_by or not draft.approved_at:
        raise ApprovalRequired(
            "this draft has not been approved by a human",
            draft_id=draft.draft_id, status=draft.status,
        )
    return ApprovedRuleSet(
        draft_id=draft.draft_id,
        bundle_hash=draft.bundle_hash,
        rules=draft.rules,
        unquantified=draft.unquantified,
        approved_by=str(draft.approved_by),
        approved_at=str(draft.approved_at),
        source_docs=draft.source_docs,
        model_name=draft.model_name,
    )


class RuleLawyer:
    """§9.7's four methods, and no fifth one that activates anything.

    ``store`` is optional only so the pure extraction helpers stay usable in a test with no
    database; with no store, drafts live for the life of the object and ``active_rules``
    still refuses to invent an approval.

    ``client`` is a callable taking the prompt mapping and returning the model's proposals.
    It is called **only** from ``draft`` — never from ``active_rules`` or from any funnel
    stage, which is §12's "no LLM in the live rejection path" (test 46).
    """

    def __init__(
        self,
        *,
        store: FieldStore | None = None,
        client: Callable[[Mapping[str, Any]], Any] | None = None,
        model_name: str = "",
        clock: Callable[[], str] | None = None,
        on_event: Callable[[str, Mapping[str, Any]], None] | None = None,
    ) -> None:
        self.store = store
        self.client = client
        self.model_name = str(model_name or "")
        self._clock = clock or _utc_now
        self._on_event = on_event
        self._memory: dict[str, DraftRuleSet] = {}

    # ---------------------------------------------------------------- events
    def _emit(self, name: str, payload: Mapping[str, Any]) -> None:
        if self._on_event is not None:
            self._on_event(name, dict(payload))

    # ---------------------------------------------------------------- drafting
    def _propose(self, corpus_wrapped: str, scope: FieldScope) -> tuple[
        tuple[DraftRule, ...], tuple[UnquantifiedRule, ...]
    ]:
        """Ask the model, and fall back to the deterministic reading if it cannot answer.

        A transport failure is not a licence to activate nothing *silently*: the corpus is
        still read deterministically, so the human sees a draft either way, and the draft
        records which model (if any) produced it.
        """
        if self.client is None:
            return extract(corpus_wrapped)
        prompt = {
            "task": "propose machine-checkable rules from the wrapped corpus",
            "corpus": str(corpus_wrapped),
            "scope": {"instrument_type": scope.instrument_type, "region": scope.region,
                      "delay": scope.delay, "universe": scope.universe},
            "operators": list(OPERATORS),
            "instruction": "Every rule must be metric <op> number. If you cannot quantify "
                           "it, return it under 'unquantified' instead of guessing.",
        }
        try:
            answer = self.client(prompt)
        except Exception:  # a model outage must not lose the corpus (§20.1, I-15)
            return extract(corpus_wrapped)
        return self._read(answer, corpus_wrapped)

    def _read(self, answer: Any, corpus_wrapped: str) -> tuple[
        tuple[DraftRule, ...], tuple[UnquantifiedRule, ...]
    ]:
        """Validate the model's answer. F-16 raises; there is no lenient path."""
        if isinstance(answer, str):
            malformed: ValueError | None = None
            try:
                answer = json.loads(answer)
            except ValueError:
                # No ``from`` clause, and raised outside the handler: ``JSONDecodeError.doc``
                # holds the model's whole answer, which quotes the untrusted corpus, and §19
                # rule 3 forbids a response body on an exception that leaves B6. ``from None``
                # would not do — it hides the cause from a rendered traceback and leaves
                # ``__context__`` pointing at it (A-9, the same shape as A-6/A-7).
                malformed = ValueError("the rule lawyer's answer is not JSON")
            if malformed is not None:
                raise malformed
        if not isinstance(answer, Mapping):
            raise ValueError(f"expected an object, got {type(answer).__name__}")
        rules: list[DraftRule] = []
        seen: set[str] = set()
        for proposal in answer.get("rules") or ():
            if not isinstance(proposal, Mapping):
                raise ValueError("each proposed rule must be an object")
            predicate, citation, confidence = validate_proposal(proposal)
            if predicate in seen:
                continue
            seen.add(predicate)
            rules.append(DraftRule(predicate, citation, confidence))
        unquantified: list[UnquantifiedRule] = []
        for item in answer.get("unquantified") or ():
            if isinstance(item, Mapping):
                text = str(item.get("text") or "").strip()
                citation = str(item.get("citation") or CITATION)
            else:
                text, citation = str(item).strip(), CITATION
            if text and text not in seen:
                seen.add(text)
                unquantified.append(UnquantifiedRule(text, citation))
        if not rules and not unquantified:
            # An empty answer is indistinguishable from a model that ignored the corpus, so
            # the deterministic reading stands in rather than producing a draft of nothing.
            return extract(corpus_wrapped)
        return tuple(rules), tuple(unquantified)

    def draft(
        self,
        *,
        corpus_wrapped: str,
        scope: FieldScope,
        model: str = "",
        source_docs: Sequence[tuple[str, str]] = (),
    ) -> DraftRuleSet:
        """Propose a rule set and store it as a ``DRAFT``. Nothing becomes active here.

        ``source_docs`` is ``(path, sha256)`` per document (§6.8): a rule cited to a doc
        whose bytes have since changed is a rule cited to something that no longer exists,
        and the digest is what makes that detectable.

        E-21: a corpus yielding zero quantified rules and five unquantified findings is
        **still stored**. The human needs to see that the doc could not be quantified; a
        draft of nothing tells them nothing.
        """
        model_name = str(model or self.model_name or "")
        rules, unquantified = self._propose(corpus_wrapped, scope)
        docs = tuple((str(path), str(digest)) for path, digest in source_docs)
        bundle = bundle_hash_of(rules, unquantified, source_docs=docs, model_name=model_name)
        existing = self.by_bundle_hash(bundle)
        if existing is not None:
            # §22: identical bytes are the same draft, not a second one. Returning the
            # stored row (which may already be APPROVED) keeps re-drafting idempotent.
            return existing
        item = DraftRuleSet(
            draft_id=f"dr_{fp6(bundle)}_{uuid4().hex[:10]}",
            source_docs=docs,
            rules=rules,
            unquantified=unquantified,
            status=STATUS_DRAFT,
            approved_by=None,
            approved_at=None,
            bundle_hash=bundle,
            model_name=model_name,
        )
        self._store_draft(item)
        self._emit("DRAFT_RULES_PROPOSED", {
            "draft_id": item.draft_id,
            "bundle_hash_fp6": fp6(bundle),
            "rule_count": len(rules),
            "unquantified_count": len(unquantified),
            "model_name": model_name,
            "region": scope.region,
        })
        return item

    # ---------------------------------------------------------------- storage
    def _store_draft(self, item: DraftRuleSet) -> None:
        self._memory[item.draft_id] = item
        if self.store is None:
            return
        self.store.insert_draft(
            draft_id=item.draft_id,
            result=_draft_payload(item),
            bundle_hash=item.bundle_hash,
            model_name=item.model_name or None,
            created_at=self._clock(),
            status=STATUS_DRAFT,
        )

    def get(self, draft_id: str) -> DraftRuleSet | None:
        """The stored draft, preferring the database over the in-memory copy.

        The database is authoritative because an approval may have arrived through B2's
        command path rather than through this object.
        """
        if self.store is not None:
            row = self.store.draft_row(str(draft_id))
            if row is not None:
                return draft_from_row(row)
        return self._memory.get(str(draft_id))

    def by_bundle_hash(self, bundle_hash: str) -> DraftRuleSet | None:
        """The draft with these exact bytes, if one already exists (§22 uniqueness)."""
        wanted = str(bundle_hash)
        if self.store is not None:
            for row in self.store.draft_rows():
                if str(row.get("bundle_hash") or "") == wanted:
                    return draft_from_row(row)
            return None
        return next(
            (item for item in self._memory.values() if item.bundle_hash == wanted), None
        )

    def list_drafts(self, *, status: str | None = None) -> tuple[DraftRuleSet, ...]:
        """Every draft, oldest first, optionally filtered by status (§9.7)."""
        if self.store is not None:
            return tuple(draft_from_row(row) for row in self.store.draft_rows(status=status))
        return tuple(
            item for item in self._memory.values()
            if status is None or item.status == str(status)
        )

    # ---------------------------------------------------------------- approval
    def approve(self, *, draft_id: str, human_id: str, bundle_hash: str) -> ApprovedRuleSet:
        """A named human approves these exact bytes, or nothing happens (§9.7, §18, F-17).

        Four refusals, each for a different bypass:

        * an unknown ``draft_id`` — there is nothing to approve;
        * an empty or system ``human_id`` (``automation``, ``scheduler``, ``claude``…) —
          §18 says no agent, scheduler or config flag may approve a bundle, and the
          database's ``trg_draft_rule_approval_human`` refuses the same names independently;
        * a ``bundle_hash`` that does not match the draft's — an approval that cannot name
          what it approved approves nothing in particular (``RuleBundleMismatch``);
        * a hash that no longer matches the *recomputed* hash of the stored rules — the row
          was edited after the human read it.

        E-22: a second approval of an already-approved draft is a **no-op** that returns the
        same ``ApprovedRuleSet``. ``APPROVED`` is terminal (§8.4), so re-approving is not an
        error to shout about; it is a duplicate command, and the second one changes nothing.
        """
        item = self.get(draft_id)
        if item is None:
            raise RuleBundleMismatch("no such draft", draft_id=str(draft_id))
        actor = str(human_id or "").strip()
        if not actor or actor.lower() in set(SYSTEM_ACTORS):
            raise ApprovalRequired(
                "rule approval requires a named human",
                draft_id=item.draft_id, actor=actor or "(empty)",
            )
        offered = str(bundle_hash or "")
        recomputed = bundle_hash_of(
            item.rules, item.unquantified,
            source_docs=item.source_docs, model_name=item.model_name,
        )
        if offered != item.bundle_hash or recomputed != item.bundle_hash:
            raise RuleBundleMismatch(
                "the approval does not name the bytes it approves",
                draft_id=item.draft_id,
                offered_fp6=fp6(offered) if offered else "(empty)",
                stored_fp6=fp6(item.bundle_hash),
                recomputed_fp6=fp6(recomputed),
            )
        if item.status == STATUS_APPROVED:
            return approved_from(item)  # E-22
        if item.status == STATUS_REJECTED:
            raise ApprovalRequired(
                "a rejected draft cannot be approved; draft a new one",
                draft_id=item.draft_id, status=item.status,
            )
        stamped = self._clock()
        if self.store is not None:
            self.store.approve_draft(
                draft_id=item.draft_id, human_id=actor,
                bundle_hash=item.bundle_hash, approved_at=stamped,
            )
        approved = DraftRuleSet(
            draft_id=item.draft_id, source_docs=item.source_docs, rules=item.rules,
            unquantified=item.unquantified, status=STATUS_APPROVED, approved_by=actor,
            approved_at=stamped, bundle_hash=item.bundle_hash, model_name=item.model_name,
        )
        self._memory[item.draft_id] = approved
        self._emit("DRAFT_RULES_APPROVED", {
            "draft_id": item.draft_id,
            "bundle_hash_fp6": fp6(item.bundle_hash),
            "human_id": actor,
            "rule_count": len(item.rules),
        })
        return approved_from(approved)

    def reject(self, *, draft_id: str, human_id: str, reason: str = "") -> DraftRuleSet:
        """A human declines a draft. Also terminal, and also not something a machine does."""
        item = self.get(draft_id)
        if item is None:
            raise RuleBundleMismatch("no such draft", draft_id=str(draft_id))
        actor = str(human_id or "").strip()
        if not actor or actor.lower() in set(SYSTEM_ACTORS):
            raise ApprovalRequired(
                "rejecting a draft is also a human act", draft_id=item.draft_id,
            )
        if item.status == STATUS_APPROVED:
            raise ApprovalRequired(
                "APPROVED is terminal; a changed rule is a new draft",
                draft_id=item.draft_id, status=item.status,
            )
        if self.store is not None:
            self.store.reject_draft(draft_id=item.draft_id, human_id=actor, reason=str(reason))
        rejected = DraftRuleSet(
            draft_id=item.draft_id, source_docs=item.source_docs, rules=item.rules,
            unquantified=item.unquantified, status=STATUS_REJECTED, approved_by=None,
            approved_at=None, bundle_hash=item.bundle_hash, model_name=item.model_name,
        )
        self._memory[item.draft_id] = rejected
        return rejected

    # ---------------------------------------------------------------- reading
    def active_rules(self, *, scope: FieldScope | None = None) -> ApprovedRuleSet | None:
        """The approved set in force, or ``None`` (§9.7).

        ``None`` is the important half of the contract. Stage 6 must read it as "no
        rule-lawyer stage ran" and never as "all rules passed" — an empty
        ``ApprovedRuleSet`` would be indistinguishable from an approval of nothing, and a
        caller that treated it as a pass would be enforcing a rule set no human signed.

        The most recently approved set wins when several exist, because approving a new
        bundle is how §8.4 says a rule change is made.
        """
        del scope  # the rule book is global today; the parameter pins §9.7's signature
        approved = [item for item in self.list_drafts(status=STATUS_APPROVED)]
        if not approved:
            return None
        approved.sort(key=lambda item: (str(item.approved_at or ""), item.draft_id))
        return approved_from(approved[-1])


__all__ = [
    "CITATION", "DEFAULT_CONFIDENCE", "OPERATORS", "STATUS_APPROVED", "STATUS_DRAFT",
    "STATUS_REJECTED", "RuleLawyer", "approved_from", "bundle_hash_of", "draft_from_row",
    "extract", "is_quantified", "normalise_predicate", "threshold_of", "validate_proposal",
]
