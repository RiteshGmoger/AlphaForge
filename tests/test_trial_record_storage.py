"""
tests/test_trial_record_storage.py

Test-before-integration for Module 1.1 (Trial Record Schema & Storage
Engine): write a winner, a loser, and a rule-rejected synthetic trial
through the schema and confirm every field round-trips, including the
full daily PnL series.

Run with:
    python3 -m unittest tests.test_trial_record_storage -v
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest

from storage.trial_record_storage import (
    TrialRecord,
    TrialRecordStorage,
    new_trial_id,
    utcnow_iso,
)


def _make_pnl_series(n_days: int, start_value: float) -> dict[str, float]:
    series = {}
    value = start_value
    for i in range(n_days):
        date = f"2026-01-{i + 1:02d}"
        value += 0.01 if i % 2 == 0 else -0.004
        series[date] = round(value, 6)
    return series


class TestTrialRecordStorage(unittest.TestCase):
    def setUp(self) -> None:
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.db_path = path
        self.store = TrialRecordStorage(self.db_path)

    def tearDown(self) -> None:
        self.store.close()
        os.remove(self.db_path)

    def _assert_round_trip(self, original: TrialRecord) -> None:
        fetched = self.store.get_trial(original.trial_id)
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched, original)

    # -- the three required scenarios: winner, loser, rule-rejected -----

    def test_winner_round_trips(self) -> None:
        parent_id = new_trial_id()
        record = TrialRecord(
            trial_id=new_trial_id(),
            created_at=utcnow_iso(),
            expression_text="ts_rank(close, 20) - ts_rank(open, 20)",
            datasets_used=["fundamental6", "price_volume"],
            operators_used=["ts_rank", "subtract"],
            region="USA",
            universe="TOP3000",
            hypothesis_text="Short-term rank reversal in intraday range.",
            metrics={"sharpe": 1.83, "returns": 0.14, "turnover": 0.07, "fitness": 1.2},
            pnl_series=_make_pnl_series(30, 0.0),
            critic_verdict={"verdict": "pass", "reasoning": "Stable across sub-periods."},
            defender_verdict={
                "probability_of_real": 0.82,
                "dsr": 1.41,
                "pbo": 0.09,
                "cscv_folds": 16,
                "reasoning": "Survives cross-region transfer with modest decay.",
            },
            prompt_config_version="prompt-v7/config-3",
            final_decision="kept",
            parent_trial_ids=[parent_id],
        )
        self.store.create_trial(record)
        self._assert_round_trip(record)

    def test_loser_round_trips(self) -> None:
        # Went all the way through Critic + Defender and was rejected on
        # the merits (high PBO) -- distinct from the rule-rejected case
        # below, which never reaches Critic/Defender at all.
        record = TrialRecord(
            trial_id=new_trial_id(),
            created_at=utcnow_iso(),
            expression_text="rank(volume) * ts_delta(close, 5)",
            datasets_used=["price_volume"],
            operators_used=["rank", "ts_delta", "multiply"],
            region="EUR",
            universe="TOP2500",
            hypothesis_text="Volume-weighted momentum, 5-day window.",
            metrics={"sharpe": 0.61, "returns": 0.02, "turnover": 0.31, "fitness": 0.28},
            pnl_series=_make_pnl_series(30, 0.0),
            critic_verdict={"verdict": "pass", "reasoning": "Passed initial screen."},
            defender_verdict={
                "probability_of_real": 0.18,
                "dsr": 0.22,
                "pbo": 0.61,
                "cscv_folds": 16,
                "reasoning": "High PBO; likely overfit to the sample window.",
            },
            prompt_config_version="prompt-v7/config-3",
            final_decision="rejected",
        )
        self.store.create_trial(record)
        self._assert_round_trip(record)

    def test_rule_rejected_round_trips_with_no_verdicts(self) -> None:
        # Rejected by the Rule Engine before it ever reached Critic/
        # Defender -- critic_verdict and defender_verdict are legitimately
        # absent, and (since the violation is structural) so is any PnL
        # series. NOTE: Shared Contracts' Trial Record field list has no
        # dedicated slot for *which* rule fired or its reasoning -- that
        # detail isn't represented here. Flagged separately for review.
        record = TrialRecord(
            trial_id=new_trial_id(),
            created_at=utcnow_iso(),
            expression_text="ts_rank(close, 20) / 0",
            datasets_used=["price_volume"],
            operators_used=["ts_rank", "divide"],
            region="USA",
            universe="TOP3000",
            metrics={},
            pnl_series={},
            final_decision="rejected",
        )
        self.store.create_trial(record)
        self._assert_round_trip(record)

    # -- explicit focus on the full daily PnL series --------------------

    def test_full_daily_pnl_series_round_trips_exactly(self) -> None:
        record = TrialRecord(
            trial_id=new_trial_id(),
            created_at=utcnow_iso(),
            expression_text="ts_zscore(close, 60)",
            metrics={"sharpe": 1.1},
            pnl_series=_make_pnl_series(252, 100.0),  # a full trading year
            final_decision="submitted",
        )
        self.store.create_trial(record)
        fetched = self.store.get_trial(record.trial_id)
        assert fetched is not None
        self.assertEqual(len(fetched.pnl_series), 252)
        self.assertEqual(fetched.pnl_series, record.pnl_series)

    # -- CRUD behavior ----------------------------------------------------

    def test_update_trial_only_touches_allowed_fields(self) -> None:
        record = TrialRecord(
            trial_id=new_trial_id(),
            created_at=utcnow_iso(),
            expression_text="rank(close)",
            final_decision=None,
        )
        self.store.create_trial(record)

        self.store.update_trial(
            record.trial_id,
            final_decision="kept",
            defender_verdict={"probability_of_real": 0.9, "reasoning": "ok"},
        )
        fetched = self.store.get_trial(record.trial_id)
        assert fetched is not None
        self.assertEqual(fetched.final_decision, "kept")
        self.assertEqual(fetched.defender_verdict, {"probability_of_real": 0.9, "reasoning": "ok"})
        self.assertEqual(fetched.expression_text, "rank(close)")  # untouched

        with self.assertRaises(ValueError):
            self.store.update_trial(record.trial_id, expression_text="not allowed")

    def test_get_missing_trial_returns_none(self) -> None:
        self.assertIsNone(self.store.get_trial("does-not-exist"))

    def test_invalid_final_decision_rejected(self) -> None:
        with self.assertRaises(ValueError):
            TrialRecord(
                trial_id=new_trial_id(),
                created_at=utcnow_iso(),
                expression_text="rank(close)",
                final_decision="maybe",
            )

    def test_migrations_are_idempotent(self) -> None:
        # Re-opening storage against the same file should not error or
        # try to re-apply migration 1.
        second = TrialRecordStorage(self.db_path)
        second.close()

    def test_b7_migration_is_additive_and_nullable_for_legacy_rows(self) -> None:
        """Migration 10 keeps pre-B7 records readable with NULL provenance."""
        legacy = TrialRecord(
            trial_id=new_trial_id(),
            created_at=utcnow_iso(),
            expression_text="rank(close)",
            metrics={"sharpe": 0.2},
            final_decision="submitted",
        )
        self.store.create_trial(legacy)
        fetched = self.store.get_trial(legacy.trial_id)
        self.assertIsNotNone(fetched)
        assert fetched is not None
        self.assertIsNone(fetched.simulation_path)
        self.assertIsNone(fetched.quota_cost)
        self.assertIsNone(fetched.parent_simulation_id)
        self.assertIsNone(fetched.child_index)
        version = self.store._conn.execute(
            "SELECT MAX(version) AS version FROM schema_migrations"
        ).fetchone()["version"]
        self.assertEqual(version, 10)

    def test_b7_provenance_round_trips_and_child_slots_are_unique(self) -> None:
        """A multisim child coordinate persists and cannot be claimed twice."""
        parent = "parent-sim-1"
        first = TrialRecord(
            trial_id=new_trial_id(),
            created_at=utcnow_iso(),
            expression_text="rank(close)",
            final_decision="submitted",
            simulation_path="REMOTE_API",
            quota_cost=1,
            parent_simulation_id=parent,
            child_index=0,
        )
        self.store.create_trial(first)
        fetched = self.store.get_trial(first.trial_id)
        self.assertIsNotNone(fetched)
        assert fetched is not None
        self.assertEqual(
            (fetched.simulation_path, fetched.quota_cost,
             fetched.parent_simulation_id, fetched.child_index),
            ("REMOTE_API", 1, parent, 0),
        )
        duplicate = TrialRecord(
            trial_id=new_trial_id(),
            created_at=utcnow_iso(),
            expression_text="rank(open)",
            final_decision="submitted",
            simulation_path="REMOTE_API",
            quota_cost=1,
            parent_simulation_id=parent,
            child_index=0,
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.create_trial(duplicate)

    def test_b7_child_index_requires_parent_and_nonnegative_values(self) -> None:
        with self.assertRaises(ValueError):
            TrialRecord(
                trial_id=new_trial_id(), created_at=utcnow_iso(),
                expression_text="rank(close)", child_index=0,
            )
        with self.assertRaises(ValueError):
            TrialRecord(
                trial_id=new_trial_id(), created_at=utcnow_iso(),
                expression_text="rank(close)", parent_simulation_id="p", child_index=-1,
            )


if __name__ == "__main__":
    unittest.main()
