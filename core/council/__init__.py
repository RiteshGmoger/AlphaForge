"""B8's council: nine seats, one frozen packet, and a verdict that binds nothing.

What this package exports, and what it deliberately does not:

- **`run_council`, `check_quorum`, the contracts, the two adversarial seats.** Everything a caller
  needs to assemble a council and read the result.
- **Not `council_ledger`.** The writer is reachable only by naming the module, so
  `from core.council import *` cannot reach a database and a reviewer sees the import line that
  can. §16.1's "the council decides nothing" holds partly because the council also *writes*
  nothing.
- **No `approve`, no `submit`, no `score`.** Grep this package for any of the three and there is
  nothing to find. The council produces advice; the gates produce verdicts; the human submits (I4).

Nothing here calls a provider or reads a clock. The seat workers do the calling, injected by the
caller, and the deadline arrives as a parameter — which is why a whole council can be tested in a
millisecond with nine functions and a fake `monotonic`.
"""

from __future__ import annotations

from .contracts import (
    ADVERSARIAL_SEATS,
    BINDING_SEATS,
    POSITIONS,
    SEAT_NAMES,
    SEAT_ORDINALS,
    SEATS,
    CouncilResult,
    CouncilState,
    FrozenPacket,
    Position,
    QuorumVerdict,
    Seat,
    SeatOutcome,
    SeatStatus,
    SeatTier,
    SeatVerdict,
    council_result_hash,
    seat_for,
)
from .devils_advocate import (
    DEVILS_ADVOCATE_FINDINGS,
    PRE_SIMULATION,
    NoveltyFacts,
    NoveltyFinding,
    attack_novelty,
    devils_advocate_opinion,
    devils_advocate_seat,
)
from .errors import (
    CouncilContractViolation,
    CouncilError,
    CouncilNotAssembled,
    PacketDisagreement,
    PacketHashMismatch,
    QuorumUndecidable,
    SeatCannotBeSkipped,
    SeatIsolationViolated,
    SeatObservationRefused,
)
from .orchestrator import (
    DEFAULT_COUNCIL_TIMEOUT_SECONDS,
    CouncilPlan,
    aborted_council,
    council_input_hash,
    run_council,
    verify_packet_hash,
)
from .packet_binding import (
    SeatCitation,
    assert_one_packet,
    binding_citations,
    citation_bundle_hash,
    citation_for,
    citations_for,
    cited_packet_hash,
    is_fully_cited,
    packets_seen,
    uncited,
)
from .prosecutor import (
    PROSECUTOR_SMELLS,
    ProsecutionFacts,
    Smell,
    prosecute,
    prosecutor_opinion,
    prosecutor_seat,
)
from .quorum import (
    MINIMUM_MODEL_OPINIONS,
    QuorumReport,
    check_quorum,
    quorum_report,
    took_a_side,
)
from .seat import (
    SeatOpinion,
    SeatWorker,
    disabled_outcome,
    failed_outcome,
    run_seat,
    timed_out_outcome,
)
from .seat_isolation import (
    FORBIDDEN_ATTRIBUTES,
    IsolationReport,
    SeatView,
    assert_barrier_held,
    assert_no_candidate_keyed_cache,
    assert_seat_isolation,
    barrier_held,
    isolated_plan,
    isolated_worker,
    isolation_report,
    shared_mutable_state,
)

__all__ = [
    "ADVERSARIAL_SEATS",
    "BINDING_SEATS",
    "DEFAULT_COUNCIL_TIMEOUT_SECONDS",
    "DEVILS_ADVOCATE_FINDINGS",
    "FORBIDDEN_ATTRIBUTES",
    "MINIMUM_MODEL_OPINIONS",
    "POSITIONS",
    "PRE_SIMULATION",
    "PROSECUTOR_SMELLS",
    "SEATS",
    "SEAT_NAMES",
    "SEAT_ORDINALS",
    "CouncilContractViolation",
    "CouncilError",
    "CouncilNotAssembled",
    "CouncilPlan",
    "CouncilResult",
    "CouncilState",
    "FrozenPacket",
    "IsolationReport",
    "NoveltyFacts",
    "NoveltyFinding",
    "PacketDisagreement",
    "PacketHashMismatch",
    "Position",
    "ProsecutionFacts",
    "QuorumReport",
    "QuorumUndecidable",
    "QuorumVerdict",
    "Seat",
    "SeatCannotBeSkipped",
    "SeatCitation",
    "SeatIsolationViolated",
    "SeatObservationRefused",
    "SeatOpinion",
    "SeatOutcome",
    "SeatStatus",
    "SeatTier",
    "SeatVerdict",
    "SeatView",
    "SeatWorker",
    "Smell",
    "aborted_council",
    "assert_barrier_held",
    "assert_no_candidate_keyed_cache",
    "assert_one_packet",
    "assert_seat_isolation",
    "attack_novelty",
    "barrier_held",
    "binding_citations",
    "check_quorum",
    "citation_bundle_hash",
    "citation_for",
    "citations_for",
    "cited_packet_hash",
    "council_input_hash",
    "council_result_hash",
    "devils_advocate_opinion",
    "devils_advocate_seat",
    "disabled_outcome",
    "failed_outcome",
    "is_fully_cited",
    "isolated_plan",
    "isolated_worker",
    "isolation_report",
    "packets_seen",
    "prosecute",
    "prosecutor_opinion",
    "prosecutor_seat",
    "quorum_report",
    "run_council",
    "run_seat",
    "seat_for",
    "shared_mutable_state",
    "timed_out_outcome",
    "took_a_side",
    "uncited",
    "verify_packet_hash",
]
