"""Module 3.2: fleet correlation orchestration over real 1.3 and CorrelationTracker."""
from __future__ import annotations
from collections.abc import Mapping, Sequence
from typing import Any
try:
    from memory_bank.query_api import MemoryBankQueryAPI
except ImportError:
    from ...memory_bank.query_api import MemoryBankQueryAPI
from .correlation_tracker import CorrelationTracker


class CorrelationFleetMonitor:
    _STABLE_DECISIONS = ("kept", "submitted")

    def __init__(self, query_api: MemoryBankQueryAPI, correlation_tracker: CorrelationTracker | None = None) -> None:
        self.query_api = query_api
        self.correlation_tracker = correlation_tracker or CorrelationTracker()

    def get_fleet_members(self) -> list[dict[str, Any]]:
        records = []
        for decision in self._STABLE_DECISIONS:
            records.extend(self.query_api.query(final_decision=decision, include_archived=False))
        records.sort(key=lambda record: (record.created_at, record.trial_id))
        seen, members = set(), []
        for record in records:
            if record.trial_id in seen:
                raise ValueError(f"duplicate stable trial_id: {record.trial_id}")
            seen.add(record.trial_id)
            members.append({"trial_id": record.trial_id, "expression": record.expression_text, "final_decision": record.final_decision, "region": record.region, "universe": record.universe, "returns": dict(record.pnl_series)})
        return members

    def build_matrix(self) -> dict[str, Any]:
        members = self.get_fleet_members()
        ids = [member["trial_id"] for member in members]
        matrix = {trial_id: {} for trial_id in ids}
        missing_pairs = []
        for index, left in enumerate(members):
            matrix[left["trial_id"]][left["trial_id"]] = 1.0
            for right in members[index + 1:]:
                value = self.correlation_tracker.calculate_pairwise_correlation(left["returns"], right["returns"])
                matrix[left["trial_id"]][right["trial_id"]] = value
                matrix[right["trial_id"]][left["trial_id"]] = value
                if value is None:
                    missing_pairs.append({"left_trial_id": left["trial_id"], "right_trial_id": right["trial_id"]})
        return {"member_ids": ids, "members": [self._public(member) for member in members], "matrix": matrix, "missing_pairs": missing_pairs, "stable_decisions": list(self._STABLE_DECISIONS)}

    def evaluate_candidate(
        self,
        *,
        expression: str,
        returns: Mapping[str, Any] | Sequence[Any],
        exclude_trial_id: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(expression, str) or not expression.strip():
            raise ValueError("expression must be a non-empty string")
        if not isinstance(returns, (Mapping, Sequence)) or isinstance(returns, (str, bytes)) or not returns:
            raise ValueError("candidate returns must be a non-empty mapping or sequence")
        members = [
            member for member in self.get_fleet_members()
            if member["trial_id"] != exclude_trial_id
        ]
        pairwise = {member["trial_id"]: self.correlation_tracker.calculate_pairwise_correlation(returns, member["returns"]) for member in members}
        valid = [(trial_id, value) for trial_id, value in pairwise.items() if value is not None]
        if valid:
            nearest_trial_id, nearest_correlation = max(valid, key=lambda item: (abs(item[1]), item[0]))
            maximum = abs(nearest_correlation)
            score = max(0.0, min(1.0, 1.0 - maximum))
            reasoning = f"Candidate compared with {len(valid)} of {len(members)} active fleet members; maximum absolute correlation is {maximum:.6f} against {nearest_trial_id}. probability_of_real is the non-redundancy score 1 - maximum absolute correlation, not a significance probability."
        else:
            nearest_trial_id = nearest_correlation = maximum = None
            score = 0.0
            reasoning = (
                "The active fleet is empty; no redundancy evidence exists, so the "
                "conservative non-redundancy score is 0.0."
                if not members
                else "No valid candidate-to-fleet correlation could be computed; "
                "the conservative non-redundancy score is 0.0."
            )
        return {"candidate_expression": expression, "excluded_trial_id": exclude_trial_id, "fleet_member_ids": [member["trial_id"] for member in members], "fleet_members": [self._public(member) for member in members], "pairwise": pairwise, "missing_member_ids": [key for key, value in pairwise.items() if value is None], "evaluated_pair_count": len(valid), "nearest_trial_id": nearest_trial_id, "nearest_correlation": nearest_correlation, "maximum_absolute_correlation": maximum, "probability_of_real": score, "reasoning": reasoning, "score_semantics": "1 - max(abs(valid candidate-to-fleet correlations))", "stable_decisions": list(self._STABLE_DECISIONS)}

    @staticmethod
    def _public(member: dict[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in member.items() if key != "returns"}
