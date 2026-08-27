"""3.1 program-wide multiple-testing budget accounting.

This is an explicit Bonferroni-style accounting policy, not a per-alpha
quality test and not a claim that the program's discoveries are calibrated.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Optional

from memory_bank.query_api import MemoryBankQueryAPI
from core.governance.budget_reservation import BudgetGate, Reservation, Refusal, BudgetState, ProgramBudgetState


@dataclass(frozen=True)
class MultipleTestingConfig:
    fwer_target: float = 0.05
    planned_trial_budget: int = 100
    include_archived: bool = True
    alpha: float | None = None
    dsr_min_trials: int | None = None
    program_alpha: float | None = None
    citation: str | None = None

    def __post_init__(self) -> None:
        if not 0 < self.fwer_target < 1:
            raise ValueError("fwer_target must be between 0 and 1")
        if self.planned_trial_budget <= 0:
            raise ValueError("planned_trial_budget must be positive")
        for name, value in (("alpha", self.alpha), ("program_alpha", self.program_alpha)):
            if value is not None and not 0 < value < 1:
                raise ValueError(f"{name} must be between 0 and 1")
        if self.dsr_min_trials is not None and self.dsr_min_trials < 2:
            raise ValueError("dsr_min_trials must be at least two")


def require_alpha(config: MultipleTestingConfig) -> float:
    from core.governance.errors import AlphaUnset

    if config.alpha is None or not config.citation:
        raise AlphaUnset("statistical alpha and its citation must be configured")
    return config.alpha


@dataclass(frozen=True)
class BudgetStatus:
    quarter: str
    trial_count: int
    fwer_target: float
    planned_trial_budget: int
    per_trial_alpha: float
    budget_consumed: float
    budget_remaining: float
    utilization: float
    status: str
    methodology: str
    query_scope: str
    counted_trial_ids: tuple[str, ...]
    limitations: tuple[str, ...]

    def to_dict(self):
        return asdict(self)


def quarter_for(value: str | datetime) -> str:
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    return f"{dt.year}-Q{((dt.month - 1) // 3) + 1}"


def quarter_bounds(quarter: str) -> tuple[str, str]:
    year, q = quarter.split("-Q")
    y, qn = int(year), int(q)
    if qn not in (1, 2, 3, 4):
        raise ValueError("quarter must be YYYY-Q1 through YYYY-Q4")
    start_month = (qn - 1) * 3 + 1
    start = datetime(y, start_month, 1, tzinfo=timezone.utc)
    if qn == 4:
        end = datetime(y + 1, 1, 1, tzinfo=timezone.utc)
    else:
        end = datetime(y, start_month + 3, 1, tzinfo=timezone.utc)
    return start.isoformat(), end.isoformat()


class MultipleTestingBudgetTracker:
    def __init__(
        self,
        query_api: MemoryBankQueryAPI,
        config: Optional[MultipleTestingConfig] = None,
        *,
        governance_db_path: str = "generation_two_governance.db",
        quartermaster_db_path: Optional[str] = None,
    ):
        self.query_api = query_api
        self.config = config or MultipleTestingConfig()
        # ``quartermaster_db_path`` is forwarded so B3's remote attempts are read
        # into the same trial counts. Without it this tracker reports only the
        # locally recorded half of the search and understates every family.
        self.governance = BudgetGate(
            governance_db_path,
            program_trial_budget=self.config.planned_trial_budget,
            quartermaster_db_path=quartermaster_db_path,
        )

    def reserve(self, family_id: str, trials: int) -> Reservation | Refusal:
        """Binding B5 reservation; the legacy status API remains read-only."""
        return self.governance.reserve(family_id, trials)

    def consume(self, reservation: Reservation, *, outcome: str, simulation_path: str, config_hash: str | None = None, reason: str | None = None, attempt_key: str | None = None):
        return self.governance.consume(reservation, outcome=outcome, simulation_path=simulation_path, config_hash=config_hash, reason=reason, attempt_key=attempt_key)

    def family_state(self, family_id: str) -> BudgetState:
        return self.governance.state(family_id)

    def program_state(self, program_id: str) -> ProgramBudgetState:
        return self.governance.program_state(program_id)

    def status(self, quarter: str) -> BudgetStatus:
        start, end = quarter_bounds(quarter)
        # 1.3 exposes inclusive bounds; apply the quarter's exclusive upper
        # bound locally so a boundary trial belongs to exactly one quarter.
        records = [r for r in self.query_api.query(created_after=start, created_before=end, include_archived=self.config.include_archived) if r.created_at < end]
        # Trial IDs are the canonical attempt identity; query/storage already
        # returns one record per primary key, and sorting makes output stable.
        ids = tuple(sorted({r.trial_id for r in records}))
        count = len(ids)
        per_trial = self.config.fwer_target / self.config.planned_trial_budget
        consumed = count * per_trial
        remaining = max(0.0, self.config.fwer_target - consumed)
        utilization = consumed / self.config.fwer_target
        return BudgetStatus(
            quarter=quarter, trial_count=count, fwer_target=self.config.fwer_target,
            planned_trial_budget=self.config.planned_trial_budget, per_trial_alpha=per_trial,
            budget_consumed=consumed, budget_remaining=remaining,
            utilization=utilization, status="over_budget" if count > self.config.planned_trial_budget else ("exhausted" if count == self.config.planned_trial_budget else "within_budget"),
            methodology="Bonferroni-style alpha accounting: per_trial_alpha = fwer_target / planned_trial_budget",
            query_scope="all Trial Records created in the quarter; pending, rejected, failed, kept, and submitted attempts count; archived inclusion is configurable",
            counted_trial_ids=ids,
            limitations=("This is budget accounting, not DSR/PBO or calibrated discovery probability.", "WorldQuant-specific multiple-testing policy is unverified.",),
        )
