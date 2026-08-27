"""Unified read view over B3 remote attempts and B5 local/pre-screen attempts."""
from __future__ import annotations
import logging
import sqlite3
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

#: Outcomes that are losers. They stay in every default count, because a search
#: whose failures are invisible cannot be corrected for multiple testing.
LOSER_OUTCOMES = frozenset(
    {"PRE_SCREEN_REJECTION", "PRE_ACCEPTANCE_FAILURE", "FAILED", "REJECTED"}
)

#: Path tokens are matched explicitly instead of by loose substring, so an
#: unrecognised path is reported rather than silently counted as zero.
REMOTE_PATHS = frozenset({"REMOTE_API", "REMOTE", "REMOTE_MULTISIM"})
LOCAL_PATHS = frozenset(
    {"BRAINLABS_LOCAL", "BRAINLABS", "LOCAL", "LOCAL_PIPELINE", "LOCAL_SCREEN"}
)


def classify_path(simulation_path: str) -> str:
    """Return ``"remote"``, ``"local"``, or ``"unclassified"`` for one path."""
    value = str(simulation_path).strip().upper()
    if value in REMOTE_PATHS:
        return "remote"
    if value in LOCAL_PATHS:
        return "local"
    return "unclassified"


@dataclass(frozen=True)
class Attempt:
    attempt_id: str
    family_id: str
    program_id: str
    outcome: str
    simulation_path: str
    config_hash: str | None
    reason: str | None
    consumed: bool
    created_at: str
    source: str = "gov_attempt_ledger"
    attempt_key: str | None = None

    @property
    def is_loser(self) -> bool:
        return self.outcome in LOSER_OUTCOMES


class TrialCount(int):
    """Integer-compatible count with auditable source and path composition."""

    def __new__(
        cls,
        total: int,
        *,
        remote: int,
        local: int,
        prescreen_rejected: int,
        sources: dict[str, int],
        include_losers: bool,
        unclassified: int = 0,
        losers: int = 0,
    ):
        value = int.__new__(cls, total)
        value.total = total
        value.remote = remote
        value.local = local
        value.prescreen_rejected = prescreen_rejected
        value.unclassified = unclassified
        value.excluded_unattributed = 0
        value.losers = losers
        value.sources = dict(sources)
        value.include_losers = include_losers
        return value


class AttemptLedger:
    """Read-only union of the B5 governance ledger and B3's ``qm_attempt_ledger``.

    B3 owns every remote attempt because the Quartermaster is the only path to
    the platform. B5 owns local screens and pre-screen rejections. Neither half
    alone is the search history, so both are read here and de-duplicated: an
    imported ``b3:<attempt_id>`` row in the governance ledger suppresses the
    direct Quartermaster row for the same attempt.
    """

    def __init__(self, governance_db_path: str | Path, *, quartermaster_db_path: str | Path | None = None):
        self.governance_db_path = str(governance_db_path)
        self.quartermaster_db_path = str(quartermaster_db_path) if quartermaster_db_path else None

    def _governance(self):
        connection = sqlite3.connect(self.governance_db_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    def _rows(self, family_id: str) -> list[Attempt]:
        connection = self._governance()
        try:
            return [
                Attempt(
                    row["attempt_id"], row["family_id"], row["program_id"],
                    row["outcome"], row["simulation_path"], row["config_hash"],
                    row["reason"], bool(row["consumed"]), row["created_at"],
                    "gov_attempt_ledger",
                    row["attempt_key"] if "attempt_key" in row.keys() else None,
                )
                for row in connection.execute(
                    "SELECT * FROM gov_attempt_ledger WHERE family_id=? "
                    "ORDER BY created_at,attempt_id",
                    (family_id,),
                ).fetchall()
            ]
        finally:
            connection.close()

    def _program_id(self, family_id: str) -> str:
        connection = self._governance()
        try:
            row = connection.execute(
                "SELECT program_id FROM gov_budget_allocation WHERE family_id=?",
                (family_id,),
            ).fetchone()
            return row["program_id"] if row else "UNKNOWN"
        finally:
            connection.close()

    def _quartermaster_rows(self, family_id: str, already: set[str]) -> list[Attempt]:
        if not self.quartermaster_db_path:
            return []
        path = Path(self.quartermaster_db_path)
        if not path.exists():
            return []
        program_id = self._program_id(family_id)
        connection = sqlite3.connect(str(path), timeout=30)
        connection.row_factory = sqlite3.Row
        try:
            if connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='qm_attempt_ledger'"
            ).fetchone() is None:
                return []
            rows = connection.execute(
                "SELECT * FROM qm_attempt_ledger WHERE family_id=? "
                "ORDER BY recorded_at,attempt_id",
                (family_id,),
            ).fetchall()
        finally:
            connection.close()
        return [
            Attempt(
                row["attempt_id"], row["family_id"] or family_id, program_id,
                row["outcome"], row["simulation_path"], None, None, True,
                row["recorded_at"], "qm_attempt_ledger", row["attempt_id"],
            )
            for row in rows
            if f"b3:{row['attempt_id']}" not in already
        ]

    def attempts(self, family_id: str, *, include_remote: bool = True) -> list[Attempt]:
        rows = self._rows(family_id)
        if include_remote:
            imported = {row.attempt_id for row in rows}
            rows.extend(self._quartermaster_rows(family_id, imported))
        return sorted(rows, key=lambda item: (item.created_at, item.attempt_id))

    def record_local_screen(
        self, family_id: str, config_hash: str, *, budget_gate=None, attempt_key: str | None = None
    ) -> Attempt:
        """A local BrainLabs screen is a real trial: free quota, not free statistics."""
        if budget_gate is None:
            raise ValueError("record_local_screen requires a BudgetGate")
        return budget_gate.record_attempt(
            family_id, outcome="LOCAL_SCREEN", simulation_path="BRAINLABS_LOCAL",
            config_hash=config_hash, attempt_key=attempt_key,
        )

    def record_pre_screen_rejection(
        self, family_id: str, reason: str, *, config_hash: str | None = None,
        budget_gate=None, attempt_key: str | None = None,
    ) -> Attempt:
        if budget_gate is None:
            raise ValueError("record_pre_screen_rejection requires a BudgetGate")
        return budget_gate.record_attempt(
            family_id, outcome="PRE_SCREEN_REJECTION", simulation_path="LOCAL_PIPELINE",
            config_hash=config_hash, reason=reason, attempt_key=attempt_key,
        )

    def count(self, family_id: str, *, include_losers: bool = True) -> TrialCount:
        values = self.attempts(family_id)
        if not include_losers:
            logger.warning(
                "survivor-only trial count requested for family %s; "
                "multiple-testing corrections must use the default count",
                family_id,
            )
        selected = values if include_losers else [
            item for item in values if not item.is_loser
        ]
        remote = local = unclassified = 0
        sources: dict[str, int] = {}
        for item in selected:
            kind = classify_path(item.simulation_path)
            if kind == "remote":
                remote += 1
            elif kind == "local":
                local += 1
            else:
                unclassified += 1
            sources[item.source] = sources.get(item.source, 0) + 1
        if unclassified:
            logger.warning(
                "family %s has %d attempts on an unclassified simulation path",
                family_id, unclassified,
            )
        return TrialCount(
            len(selected), remote=remote, local=local,
            prescreen_rejected=sum(
                item.outcome == "PRE_SCREEN_REJECTION" for item in selected
            ),
            sources=sources, include_losers=include_losers,
            unclassified=unclassified,
            losers=sum(item.is_loser for item in selected),
        )

    def losers(self, family_id: str) -> list[Attempt]:
        return [item for item in self.attempts(family_id) if item.is_loser]

    def by_path(self, family_id: str) -> dict[str, int]:
        result: dict[str, int] = {}
        for item in self.attempts(family_id):
            result[item.simulation_path] = result.get(item.simulation_path, 0) + 1
        return result

    def losers_complete(self, family_id: str) -> bool:
        """Derive whether the ledger accounts for every trial the budget spent.

        This is checkable arithmetic rather than a caller's promise: budget is
        only ever decremented alongside an appended attempt row, so if consumed
        capacity exceeds recorded consuming attempts, attempts are missing --
        and missing attempts are overwhelmingly losers, because winners are the
        ones someone bothered to record.
        """
        connection = self._governance()
        try:
            recorded = int(
                connection.execute(
                    "SELECT COALESCE(sum(consumed),0) FROM gov_attempt_ledger "
                    "WHERE family_id=?",
                    (family_id,),
                ).fetchone()[0]
            )
            spent = int(
                connection.execute(
                    """SELECT COALESCE(sum(trials-remaining),0)
                       FROM gov_budget_reservation
                       WHERE family_id=? AND state IN ('CONSUMED','RESERVED')""",
                    (family_id,),
                ).fetchone()[0]
            )
        finally:
            connection.close()
        return recorded >= spent
