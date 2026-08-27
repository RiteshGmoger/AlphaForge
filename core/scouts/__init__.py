"""B6's model-assisted scouts: the one screening call, the rule lawyer, the auditor.

Three modules, three different relationships with a model, and the difference is the point:

* ``semantic_screener`` is **the** model call in the funnel (§11) and its answer is checked
  against the pinned snapshot before it can remove a field;
* ``rule_lawyer`` lets a model *propose* rules that only a named human can activate (§12);
* ``provenance_auditor`` computes its verdicts deterministically and lets a model only
  *narrate* them (§13).

None of them may be called from the deterministic stages. That is §12's "no LLM in the live
rejection path", and it is why this package exposes no function a filter could reach for.
"""
from __future__ import annotations

from . import provenance_auditor, rule_lawyer, semantic_screener
from .provenance_auditor import ProvenanceAuditor, audit, audit_all, narrate, worst
from .rule_lawyer import RuleLawyer, bundle_hash_of, is_quantified, validate_proposal
from .semantic_screener import SemanticScreener

__all__ = [
    "ProvenanceAuditor", "RuleLawyer", "SemanticScreener", "audit", "audit_all",
    "bundle_hash_of", "is_quantified", "narrate", "provenance_auditor", "rule_lawyer",
    "semantic_screener", "validate_proposal", "worst",
]
