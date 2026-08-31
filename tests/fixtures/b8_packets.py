"""§3.2's row: "frozen evidence packets covering: complete, partial, all-`MISSING`,
`WARNING`-bearing, local-only".

Five packets, and the reason there are five rather than one parameterised builder is that each one
is a *different claim about what is known*, and B8 has to treat those five claims differently:

- **complete** — nineteen `AVAILABLE` sets and `missing_evidence=()`. That empty tuple is §9.7's
  assertion "we computed this and nothing is missing", which is why `EvidencePacket` refuses `None`
  there. It is the only one of the five a gate chain may pass on every check.
- **partial** — some sets `NOT_FETCHED`, some `MISSING`, and the difference preserved. F-21: a set is
  `MISSING` only when the platform said so; "we did not ask" and "we asked and could not tell" are
  separate facts and collapsing them writes a false statement into a hash a council will cite.
- **all-missing** — E-21's packet. It still builds and still hashes: a packet with nothing in it is
  evidence *about the absence*, and refusing to construct it would leave the caller with no artefact
  to attach a `NOT_EVALUATED` to.
- **warning-bearing** — a `WARNING` child, whose `platform_message` survives in full in `facts`
  (§32 case 113). "Succeeded, with this reservation" is a different research fact from "succeeded",
  and the packet is the only durable place a human reads the reservation.
- **local-only** — `BRAINLABS_LOCAL`, `quota_cost="UNKNOWN"`, `promotion_eligible=False`. I8: local
  evidence may never promote. The contract enforces the flag, so this fixture exists to give B8's
  gates something real to refuse rather than a hand-built mock that could disagree with the type.

**Frozen means frozen.** Every packet takes a fixed `created_at` and every hash is therefore stable
across runs, which is what lets a test assert a `packet_hash` rather than assert that two of them
agree. Nothing here reads a clock and nothing here calls a gateway.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from core.contracts.dtos import (
    RECORD_SET_NAMES, Provenance, RecordSetAvailability, RecordSetRef, SimulationPath,
)
from core.evidence.record_sets import DECISION_SETS, title_for
from core.simulation.contracts import EvidencePacket

__all__ = [
    "BUILT_AT",
    "CONFIG_HASH",
    "DECISION_SET_NAMES",
    "PACKET_BUILDERS",
    "PREREG_ID",
    "RULE_BUNDLE_HASH",
    "all_missing_packet",
    "complete_packet",
    "local_only_packet",
    "local_only_refused",
    "packet",
    "partial_packet",
    "provenance_for",
    "refs_with",
    "warning_packet",
]

#: The one timestamp in this file. A fixed value rather than `now()`, so a packet hash is a constant
#: a test can pin and a rebuild produces the same artefact (§5.7).
BUILT_AT = "2026-08-01T00:00:00+00:00"

#: Hashes that look like hashes without pretending to be digests of anything. A packet's
#: `config_hash` is opaque to B8 — it is compared, never recomputed — so a readable placeholder is
#: more honest here than a real `sha256` of a fixture string nobody will ever reproduce.
CONFIG_HASH = "sha256:" + "c0" * 32
RULE_BUNDLE_HASH = "sha256:" + "b1" * 32
PREREG_ID = "prereg-fixture-001"


def provenance_for(entity_id: str, *, status: str = "COMPLETE") -> Provenance:
    """A `Provenance` with `created_at` supplied, defeating the DTO's `_now` default factory."""
    return Provenance(
        entity_id=str(entity_id),
        created_at=BUILT_AT,
        config_hash=CONFIG_HASH,
        rule_bundle_hash=RULE_BUNDLE_HASH,
        status=str(status),
    )


def refs_with(
    availability: Mapping[str, RecordSetAvailability] | None = None,
    *,
    default: RecordSetAvailability = RecordSetAvailability.AVAILABLE,
) -> tuple[RecordSetRef, ...]:
    """All nineteen refs, in `RECORD_SET_NAMES` order, with named exceptions.

    Always nineteen. §9.1: "a packet with `NOT_FETCHED` sets is incomplete, not empty" — a packet
    that dropped its unavailable sets would make a gap indistinguishable from a set that was never
    part of the platform, and the ref list is inside the packet hash.
    """
    overrides = dict(availability or {})
    return tuple(
        RecordSetRef(
            name=name,
            title=title_for(name),
            availability=overrides.get(name, default),
            source="recordsets",
            fetched_at=BUILT_AT if overrides.get(name, default) is RecordSetAvailability.AVAILABLE
            else None,
        )
        for name in RECORD_SET_NAMES
    )


def _missing_from(refs: Sequence[RecordSetRef], *extra: str) -> tuple[str, ...]:
    """Every non-`AVAILABLE` set name, plus whatever else the caller knows is absent.

    Derived from the refs rather than listed, so a fixture cannot claim a packet is complete while
    carrying a `MISSING` set. That disagreement is exactly what `missing_evidence` being inside the
    hash is meant to make impossible, and a fixture that could produce it would be testing nothing.
    """
    found = {
        ref.name for ref in refs if ref.availability is not RecordSetAvailability.AVAILABLE
    }
    found.update(str(item) for item in extra)
    return tuple(sorted(found))


def packet(
    *,
    packet_id: str,
    refs: Sequence[RecordSetRef],
    facts: Mapping[str, Any] | None = None,
    derived: Mapping[str, Any] | None = None,
    missing_evidence: Sequence[str] = (),
    simulation_path: SimulationPath = SimulationPath.REMOTE_API,
    quota_cost: int | str = 1,
    promotion_eligible: bool = True,
    sample_count: int = 1,
    alpha_id: str | None = "alpha-fixture-001",
    window: tuple[str | None, str | None] = ("2021-01-04", "2026-07-31"),
) -> EvidencePacket:
    """One packet with every field supplied. No defaults that could stand in for a measurement.

    `sample_count` defaults to `1` rather than `0`: it is the multiple-comparison denominator, and a
    zero there would make a deflated-Sharpe calculation divide by nothing rather than report that it
    cannot be computed.
    """
    return EvidencePacket(
        packet_id=str(packet_id),
        child_id=f"child-{packet_id}",
        parent_id=f"parent-{packet_id}",
        alpha_id=alpha_id,
        simulation_path=simulation_path,
        quota_cost=quota_cost,
        promotion_eligible=promotion_eligible,
        config_hash=CONFIG_HASH,
        rule_bundle_hash=RULE_BUNDLE_HASH,
        prereg_id=PREREG_ID,
        record_sets=tuple(refs),
        facts=dict(facts or {}),
        derived=dict(derived or {}),
        pnl_window_start=window[0],
        pnl_window_end=window[1],
        sample_count=int(sample_count),
        provenance=provenance_for(packet_id),
        missing_evidence=tuple(missing_evidence),
    )


def _coverage(state: str, *, ratio: float | None, reason: str | None = None) -> dict[str, Any]:
    """The `derived["coverage"]` block, shaped the way `coverage_check` shapes it."""
    return {
        "coverage": {
            "state": state,
            "observed_ratio": ratio,
            "threshold": 0.90,
            "final_count": 2900 if ratio is not None else None,
            "reason_code": reason,
        },
        "correlation_ready": ratio is not None,
        "window_source": "daily-pnl" if ratio is not None else "none",
    }


def complete_packet() -> EvidencePacket:
    """Nineteen `AVAILABLE` sets, coverage measured, nothing missing. Promotable.

    The one packet where `missing_evidence == ()` — and it has to be reachable, or §9.7's assertion
    is a state the system can describe and never produce, which is the same as not having it.
    """
    refs = refs_with()
    return packet(
        packet_id="packet-complete",
        refs=refs,
        facts={"child_status": "COMPLETE", "correlation_basis": "daily-pnl", "sharpe": 2.41},
        derived=_coverage("PASS", ratio=0.97),
        missing_evidence=_missing_from(refs),
    )


def partial_packet() -> EvidencePacket:
    """Some sets `NOT_FETCHED`, some `MISSING`, and the two kept apart (F-21).

    `coverage` is `MISSING` — the platform said so — while the three by-sector sets are
    `NOT_FETCHED`, because nobody asked for them. Both land in `missing_evidence`, since the packet
    does not carry them either way; the *ref* beside each entry is what still says why. A single
    `MISSING` for both would record "the platform has no coverage data" about a set we never
    requested.
    """
    refs = refs_with({
        "coverage": RecordSetAvailability.MISSING,
        "coverage-by-industry": RecordSetAvailability.MISSING,
        "average-size-by-sector": RecordSetAvailability.NOT_FETCHED,
        "pnl-by-sector": RecordSetAvailability.NOT_FETCHED,
        "sharpe-by-sector": RecordSetAvailability.UNKNOWN,
    })
    return packet(
        packet_id="packet-partial",
        refs=refs,
        facts={"child_status": "COMPLETE", "correlation_basis": "daily-pnl"},
        derived=_coverage("COVERAGE_UNKNOWN", ratio=None, reason="COVERAGE_SET_MISSING"),
        missing_evidence=_missing_from(refs, "coverage:unmeasured"),
        promotion_eligible=False,
    )


def all_missing_packet() -> EvidencePacket:
    """E-21: every set `MISSING`, no window, no alpha id — and it still builds and still hashes.

    `alpha_id=None` is the case the schema's note describes: "None on a failed child; absence is a
    fact". `promotion_eligible=False` is not a choice here — a packet with no evidence cannot be
    promotable — but it is passed explicitly so the reason is on the page.
    """
    refs = refs_with(default=RecordSetAvailability.MISSING)
    return packet(
        packet_id="packet-all-missing",
        refs=refs,
        facts={"child_status": "FAIL"},
        derived=_coverage("COVERAGE_UNKNOWN", ratio=None, reason="NO_RECORD_SETS"),
        missing_evidence=_missing_from(
            refs, "basis:daily-pnl", "window:pnl", "PACKET_CHILD_HAS_NO_ALPHA_ID"
        ),
        promotion_eligible=False,
        alpha_id=None,
        sample_count=0,
        window=(None, None),
    )


def warning_packet() -> EvidencePacket:
    """A `WARNING` child, with the platform's complaint carried in full (§32 case 113).

    The message is in `facts`, inside the hash, because evidence may hold platform text; the *event*
    that announced this child carried only a `warning_fp6`, because a log line may not (§26). The
    packet is otherwise complete, which is the point: a `WARNING` is a successful simulation with a
    reservation attached, not a failure, and a gate chain that treated it as either extreme would be
    wrong.
    """
    refs = refs_with()
    return packet(
        packet_id="packet-warning",
        refs=refs,
        facts={
            "child_status": "WARNING",
            "correlation_basis": "daily-pnl",
            "platform_message": "[EVIDENCE]LOW_COVERAGE: fewer instruments than expected[/EVIDENCE]",
        },
        derived=_coverage("WARN", ratio=0.91),
        missing_evidence=_missing_from(refs),
        promotion_eligible=False,
    )


def local_only_packet() -> EvidencePacket:
    """I8: BrainLabs evidence, `quota_cost="UNKNOWN"`, and never promotable.

    `promotion_eligible=False` is not this fixture's choice. `EvidencePacket.__post_init__` **raises**
    `PacketFieldMissing` for a promotable non-`REMOTE_API` packet, so the eligible-and-local packet
    B8 would have to refuse is unconstructable — which is a stronger guarantee than a flag quietly
    flipped to `False`, and the reason a gate does not need to re-check it. `local_only_refused()`
    below is that refusal, for a test that wants to assert it rather than take this on trust.

    `quota_cost` is the literal `"UNKNOWN"` rather than `0`: a local run costs *something we cannot
    see*, and a zero would let a quota report add it up as free.
    """
    refs = refs_with({"coverage": RecordSetAvailability.NOT_FETCHED})
    return packet(
        packet_id="packet-local-only",
        refs=refs,
        facts={"child_status": "COMPLETE", "correlation_basis": "daily-pnl"},
        derived=_coverage("PASS", ratio=0.95),
        missing_evidence=_missing_from(refs),
        simulation_path=SimulationPath.BRAINLABS_LOCAL,
        quota_cost="UNKNOWN",
        promotion_eligible=False,
    )


def local_only_refused() -> EvidencePacket:
    """The construction I8 forbids, for a test to wrap in `pytest.raises(PacketFieldMissing)`.

    Returns nothing in practice — it raises. A fixture rather than three lines inlined in a test so
    that the *only* place this repository asks for a promotable local packet is one named function,
    findable by grep on the day someone wonders whether anything still does.
    """
    return packet(
        packet_id="packet-local-promotable",
        refs=refs_with(),
        simulation_path=SimulationPath.BRAINLABS_LOCAL,
        quota_cost="UNKNOWN",
        promotion_eligible=True,
    )


#: The five, by the word §3.2 uses for each. A mapping rather than a tuple so a parameterised test
#: reports "all_missing" in its id instead of an index a reader has to count out.
PACKET_BUILDERS = {
    "complete": complete_packet,
    "partial": partial_packet,
    "all_missing": all_missing_packet,
    "warning": warning_packet,
    "local_only": local_only_packet,
}

#: The four sets a decision actually needs, re-exported so a test can name them without importing
#: `core.evidence.record_sets` for one tuple.
DECISION_SET_NAMES: tuple[str, ...] = tuple(DECISION_SETS)
