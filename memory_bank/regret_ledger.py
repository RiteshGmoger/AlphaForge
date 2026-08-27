"""Module 1.13 -- read-only Critic regret ledger."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

try:
    from memory_bank.query_api import MemoryBankQueryAPI
    from storage.trial_record_storage import TrialRecord
except ImportError:
    from .query_api import MemoryBankQueryAPI
    from ..storage.trial_record_storage import TrialRecord

@dataclass(frozen=True)
class RegretEntry:
    trial_id: str
    expression_text: str
    original_critic_verdict: dict[str, Any]
    later_outcome: dict[str, Any]
    disagreement: bool
    evidence: str

@dataclass(frozen=True)
class RegretReport:
    entries: tuple[RegretEntry, ...]
    evaluated_count: int
    disagreement_count: int

class RegretLedger:
    """Compare rejected Critic records with an explicit later re-evaluation."""
    def __init__(self, query_api: MemoryBankQueryAPI) -> None:
        self.query_api = query_api

    def rejected_trials(self) -> list[TrialRecord]:
        """Read all records through 1.3 and retain Critic-rejected trials."""
        return [
            record for record in self.query_api.query()
            if isinstance(record.critic_verdict, dict)
            and record.critic_verdict.get("verdict") == "fail"
        ]

    def re_evaluate(
        self,
        evaluator: Callable[[TrialRecord], Mapping[str, Any]],
    ) -> RegretReport:
        """Run the supplied later-outcome trigger and report disagreements.

        The evaluator is deliberately injected: this module does not run a
        simulator, resurrect a candidate, or alter historical records. It must
        return ``{"verdict": "pass"|"fail", ...}``; extra keys are retained
        as auditable later evidence.
        """
        entries: list[RegretEntry] = []
        for record in self.rejected_trials():
            outcome = dict(evaluator(record))
            later_verdict = outcome.get("verdict")
            if later_verdict not in {"pass", "fail"}:
                raise ValueError("re-evaluation outcome verdict must be 'pass' or 'fail'")
            disagreement = later_verdict == "pass"
            evidence = str(outcome.get("reasoning", outcome.get("evidence", "")))
            entries.append(RegretEntry(
                trial_id=record.trial_id,
                expression_text=record.expression_text,
                original_critic_verdict=dict(record.critic_verdict or {}),
                later_outcome=outcome,
                disagreement=disagreement,
                evidence=evidence,
            ))
        return RegretReport(tuple(entries), len(entries), sum(e.disagreement for e in entries))
