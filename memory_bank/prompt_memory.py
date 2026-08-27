"""
memory_bank/prompt_memory.py

Module 1.11 -- Prompt Memory.

Turns "which prompt/config versions have historically produced
winners" from a guess into a number: groups Trial Records by
prompt_config_version and ranks them by outcome. Read-only -- this
module never touches the Generator and never writes anything. It only
surfaces a report; Prompt/Config A-B Testing (5.2) is what's meant to
act on it.

Wired to the REAL Module 1.3 (memory_bank/query_api.py --
MemoryBankQueryAPI), per the roadmap brief's own wording: Trial
Records reach this module "via 1.3," not directly off 1.1. 1.3's own
module spec forbids aggregation ("consumers do their own math after
fetching") -- the grouping/ranking below is exactly that math, done on
1.3's query() output, in this module, not inside 1.3.

Unlike 1.2 and 1.3 (which both had to reach into TrialRecordStorage's
private internals -- ._conn, ._UPDATABLE_FIELDS -- for gaps 1.1's
public surface didn't cover), this module doesn't need to reach past
1.3's public surface at all: query() and get_by_id() are enough. Two
real design decisions surfaced while wiring this up, neither fixed by
touching 1.1 or 1.3 (both untouched):

1. Ranking by raw win rate rewards small lucky samples (a 1-for-1
   prompt version would rank above a 40-for-50 one). rank_prompts()
   sorts by the lower bound of the Wilson score interval instead --
   still reports raw win_rate per version, but doesn't let sample-size
   noise outrank a real track record. This is a genuine judgment call,
   not something 1.3 or the roadmap brief specifies -- flagged in case
   a simpler raw-rate ranking is actually what's wanted instead.
2. rank_prompts()'s **query_filters are forwarded straight through to
   1.3's query(), so callers can narrow by region/date/etc. before
   ranking. final_decision is explicitly blocked from that
   pass-through and raises ValueError -- letting it through would
   pre-filter away exactly the losses/pending trials this module needs
   to count, silently turning every remaining version into a "100% (or
   0%) win rate."

Upstream / Downstream (per roadmap): 1.3 / Prompt-Config A-B Testing
(5.2).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

try:
    from memory_bank.query_api import MemoryBankQueryAPI
except ImportError:
    from .query_api import MemoryBankQueryAPI
try:
    from storage.trial_record_storage import TrialRecord
except ImportError:
    from ..storage.trial_record_storage import TrialRecord

# A trial counts as a "win" for prompt-ranking purposes if it survived
# to one of these terminal states; "rejected" is a loss. A trial with
# final_decision=None hasn't been decided yet and counts as neither --
# see PromptConfigStats.pending.
WIN_DECISIONS = ("kept", "submitted")
LOSS_DECISIONS = ("rejected",)

_Z_95 = 1.96  # Wilson interval z-score for ~95% confidence


def _wilson_lower_bound(wins: int, n: int, z: float = _Z_95) -> float:
    """Lower bound of the Wilson score confidence interval for a
    binomial proportion (`wins` out of `n` trials). Used instead of
    raw win_rate for ranking so a single lucky win (1/1 = 100% raw)
    doesn't outrank a large, consistent track record (40/50 = 80% raw,
    but a tighter, more trustworthy interval) -- see module docstring,
    decision #1."""
    if n <= 0:
        raise ValueError("_wilson_lower_bound requires n > 0")
    p_hat = wins / n
    denom = 1 + z * z / n
    center = (p_hat + z * z / (2 * n)) / denom
    margin = (z / denom) * math.sqrt(p_hat * (1 - p_hat) / n + z * z / (4 * n * n))
    return center - margin


@dataclass
class PromptConfigStats:
    """One prompt_config_version's track record, per the Trial Records
    currently visible through 1.3 (optionally narrowed by a filter)."""

    prompt_config_version: str
    wins: int
    losses: int
    pending: int
    total: int  # wins + losses + pending
    win_rate: Optional[float]            # wins / (wins + losses); None if never decided
    wilson_lower_bound: Optional[float]  # ranking score; None if never decided
    avg_sharpe_of_wins: Optional[float]  # mean metrics["sharpe"] across winning trials that have it


class PromptMemory:
    """Groups and ranks Trial Records by prompt_config_version, via
    1.3's query API.

    Args:
        query_api: MemoryBankQueryAPI to read through. If not given, a
            fresh one is opened at db_path -- mirrors 1.2's
            MemoryBankWriter / 1.3's MemoryBankQueryAPI constructor
            shape so all three can point at the same store the same way.
        db_path: Only used when `query_api` isn't given.
    """

    def __init__(
        self,
        query_api: Optional[MemoryBankQueryAPI] = None,
        db_path: str = "generation_two_memory_bank.db",
    ):
        self.query_api = query_api if query_api is not None else MemoryBankQueryAPI(db_path=db_path)

    def rank_prompts(self, min_samples: int = 0, **query_filters: Any) -> List[PromptConfigStats]:
        """
        Fetch Trial Records via 1.3 (optionally narrowed by any filter
        MemoryBankQueryAPI.query() accepts -- region=, dataset=,
        created_after=, etc.), group by prompt_config_version, and
        rank by Wilson-lower-bound win rate (see module docstring,
        decision #1). Trials with prompt_config_version=None are
        skipped -- see untagged_trial_count().

        Args:
            min_samples: drop any version with fewer than this many
                *decided* (win+loss) trials. Default 0 keeps
                everything, including versions with zero decided
                trials so far (they sort last, with win_rate=None).
            **query_filters: forwarded to MemoryBankQueryAPI.query().
                final_decision is not allowed here -- see module
                docstring, decision #2.
        """
        if "final_decision" in query_filters:
            raise ValueError(
                "rank_prompts() cannot be called with final_decision= -- "
                "pre-filtering by decision status would hide the losses "
                "and/or pending trials this ranking needs to count, making "
                "every remaining version look like a 100% (or 0%) win "
                "rate. Filter by region/dataset/date/etc. instead, or call "
                "query_api.query() directly if you specifically want e.g. "
                "only rejected trials."
            )

        records = self.query_api.query(**query_filters)

        groups: Dict[str, List[TrialRecord]] = {}
        for record in records:
            if record.prompt_config_version is None:
                continue
            groups.setdefault(record.prompt_config_version, []).append(record)

        stats: List[PromptConfigStats] = []
        for version, group in groups.items():
            wins = sum(1 for r in group if r.final_decision in WIN_DECISIONS)
            losses = sum(1 for r in group if r.final_decision in LOSS_DECISIONS)
            decided = wins + losses
            if decided < min_samples:
                continue
            pending = len(group) - decided

            win_rate = wins / decided if decided > 0 else None
            wilson = _wilson_lower_bound(wins, decided) if decided > 0 else None

            win_sharpes = [
                r.metrics["sharpe"]
                for r in group
                if r.final_decision in WIN_DECISIONS and isinstance(r.metrics.get("sharpe"), (int, float))
            ]
            avg_sharpe = sum(win_sharpes) / len(win_sharpes) if win_sharpes else None

            stats.append(
                PromptConfigStats(
                    prompt_config_version=version,
                    wins=wins,
                    losses=losses,
                    pending=pending,
                    total=len(group),
                    win_rate=win_rate,
                    wilson_lower_bound=wilson,
                    avg_sharpe_of_wins=avg_sharpe,
                )
            )

        # Versions with a decided trial history rank first (best Wilson
        # bound first, ties broken by larger sample); versions with
        # nothing decided yet sort last, since there's nothing to rank.
        stats.sort(
            key=lambda s: (
                s.wilson_lower_bound is None,
                -(s.wilson_lower_bound or 0.0),
                -s.total,
            )
        )
        return stats

    def untagged_trial_count(self, **query_filters: Any) -> int:
        """How many trials (matching any given 1.3 filter) have no
        prompt_config_version set, and so are invisible to
        rank_prompts(). Surfaces the module spec's own named
        precondition risk ("Must pre-exist: ... that callers actually
        populate the prompt/config field") as a number instead of a
        silent gap."""
        records = self.query_api.query(**query_filters)
        return sum(1 for r in records if r.prompt_config_version is None)

    def best_prompt_config_version(self, min_samples: int = 1) -> Optional[str]:
        """Convenience for 5.2: the single top-ranked
        prompt_config_version with at least `min_samples` decided
        trials, or None if nothing qualifies yet. Still just
        surfacing -- does not touch the Generator (see module spec's
        "Must NOT do")."""
        for s in self.rank_prompts(min_samples=min_samples):
            return s.prompt_config_version
        return None
