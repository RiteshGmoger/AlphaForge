"""§5.8's three caps — platform overfitting prohibitions, not tuning parameters.

`2.md:3491` states them as prohibitions. That word is the whole design of this module:

- They are module constants, not config keys, so **no configuration path can raise them**
  (test 133). A `sweep.max_variants` setting would be read by someone in a hurry on a day
  the sweep felt too small, and the platform's rule would quietly become a preference.
- Exceeding one **raises**; it never truncates. A truncated sweep looks like a completed
  sweep, and the researcher then believes twelve of their twenty variants were the whole
  answer — which is worse than being stopped, because it produces a confident conclusion
  from a partial search.
- The variant and candidate caps are additionally enforced by database triggers
  (`trg_sweep_cap_variants`, `trg_sweep_cap_candidates`), because an application check is
  removed by the next refactor and a trigger is not.

**B1 does not carry these numbers.** `core/worldquant/capability_profile.py` transcribes the
platform facts B0–B7 needed and these three were not among them, so B8 transcribes them here
with the citation rather than reaching into a table that does not have them. That is a
deviation from U-5's "read, never retype" and it is recorded in `docs/backend/B8_RESULTS.md`;
the alternative — editing B1 from inside B8 — would put a B8-only fact in a file five other
parts import, which is the worse of the two.

Pure: no clock, no network, no provider, no config, no randomness.
"""

from __future__ import annotations

__all__ = [
    "CANDIDATES_PER_VERSION",
    "CAP_CITATION",
    "ROUNDS_WITHOUT_REAUTH",
    "SWEEP_CAPS",
    "VARIANTS_PER_ROUND",
]

#: Where the three numbers come from, in the same spelling B1's `CITATIONS` uses.
CAP_CITATION = "2.md:3491"

#: At most twelve variants may be enumerated in one authorised round.
VARIANTS_PER_ROUND = 12

#: At most three rounds may run before a fresh, recorded authorisation is required.
#: Re-authorisation is a human or Judge act with an audit row, never a counter reset — the
#: distinction matters because a reset leaves no record that anyone decided to continue.
ROUNDS_WITHOUT_REAUTH = 3

#: At most thirty-six candidates may exist for one hypothesis version, across all its rounds.
CANDIDATES_PER_VERSION = 36

#: The three caps as data, so a report can render them without a third copy of the numbers.
SWEEP_CAPS: dict[str, int] = {
    "variants_per_round": VARIANTS_PER_ROUND,
    "rounds_without_reauth": ROUNDS_WITHOUT_REAUTH,
    "candidates_per_version": CANDIDATES_PER_VERSION,
}
