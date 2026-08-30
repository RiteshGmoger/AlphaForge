"""Generate `tests/fixtures/packet_hashes.json` from the builder itself.

Run this only when a deliberate change to `PACKET_HASH_FIELDS` or to the canonical serialiser
makes the checked-in hashes wrong. The point of the fixture is that it is *not* recomputed at
test time: a test that rebuilds the expected value from the same code it is checking proves
only that the code is self-consistent. Regenerating it is therefore a reviewed act, and the
diff is the record of it.
"""
from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

from core.contracts.dtos import RecordSetAvailability, RecordSetRef, SimulationPath
from core.evidence import packet_builder
from core.evidence.packet_schema import decode
from core.evidence.record_sets import RECORD_SET_NAMES, title_for
from core.simulation.contracts import ChildResult

HERE = pathlib.Path(__file__).resolve().parent
SAMPLE = json.loads((HERE / "record_sets_sample.json").read_text())

CHILD = ChildResult(
    child_id="CHILD-0001", parent_id="PARENT-0001", child_index=0,
    correlation_id="corr-fixture-0", alpha_id="ALPHA-0001", status="COMPLETE",
    simulation_path=SimulationPath.REMOTE_API, quota_cost=10, promotion_eligible=True,
    resolved_at="2026-01-15T10:00:00Z",
)
CREATED_AT = "2026-01-15T10:05:00Z"


def refs(availability: dict[str, str]) -> tuple[RecordSetRef, ...]:
    return tuple(
        RecordSetRef(
            name=name, title=title_for(name),
            availability=RecordSetAvailability(availability.get(name, "NOT_FETCHED")),
            source="recordsets",
            fetched_at=CREATED_AT if availability.get(name) == "AVAILABLE" else None,
        )
        for name in RECORD_SET_NAMES
    )


def tables() -> dict[str, object]:
    out = {}
    for name, case in SAMPLE["sets"].items():
        body = case.get("body")
        if body:
            out[name] = decode(body, expected_name=name)
    return out


def entry(packet) -> dict[str, object]:
    return {
        "packet_id": packet.packet_id,
        "packet_hash": packet.packet_hash,
        "schema_version": packet.schema_version,
        "sample_count": packet.sample_count,
        "pnl_window_start": packet.pnl_window_start,
        "pnl_window_end": packet.pnl_window_end,
        "missing_evidence": list(packet.missing_evidence or ()),
    }


def build(**kwargs):
    base = dict(
        child=CHILD, prereg_id="PREREG-0001", rule_bundle_hash="RB-0001",
        config_hash="CFG-0001", created_at=CREATED_AT,
    )
    base.update(kwargs)
    return packet_builder.build(**base)


CASES: dict[str, object] = {}

# 1. Nothing fetched. The floor case: nineteen NOT_FETCHED refs, no series, no window.
CASES["nothing_fetched"] = entry(build(record_sets=refs({}), tables={}))

# 2. The full mixed-availability fixture.
mixed = refs(SAMPLE["availability"])
CASES["mixed_availability"] = entry(build(record_sets=mixed, tables=tables()))

# 3. The same packet at the next schema version -- a different id AND a different hash.
CASES["mixed_availability_v2"] = entry(
    build(record_sets=mixed, tables=tables(), schema_version=2)
)

# 4. One field changed: the config hash. Proves the hash covers the configuration.
CASES["different_config_hash"] = entry(
    build(record_sets=mixed, tables=tables(), config_hash="CFG-0002")
)

# 5. One field changed: the rule bundle. Proves the hash covers the rules the packet was
#    judged under, which is what makes a re-judged alpha a different packet.
CASES["different_rule_bundle"] = entry(
    build(record_sets=mixed, tables=tables(), rule_bundle_hash="RB-0002")
)

# 6. A warning child. Same evidence, different status, so a different hash: a WARNING packet
#    is not interchangeable with a COMPLETE one even when every number matches.
CASES["warning_child"] = entry(
    build(
        child=ChildResult(
            child_id="CHILD-0002", parent_id="PARENT-0001", child_index=1,
            correlation_id="corr-fixture-1", alpha_id="ALPHA-0002", status="WARNING",
            simulation_path=SimulationPath.REMOTE_API, quota_cost=10,
            promotion_eligible=True, resolved_at="2026-01-15T10:00:01Z",
        ),
        record_sets=mixed, tables=tables(),
    )
)

# 7. Promotion turned off and nothing else. Proves `promotion_eligible` is hashed material:
#    the same evidence with a different verdict attached is a different packet.
CASES["not_promotion_eligible"] = entry(
    build(
        child=ChildResult(
            child_id="CHILD-0001", parent_id="PARENT-0001", child_index=0,
            correlation_id="corr-fixture-0", alpha_id="ALPHA-0001", status="COMPLETE",
            simulation_path=SimulationPath.REMOTE_API, quota_cost=10,
            promotion_eligible=False, resolved_at="2026-01-15T10:00:00Z",
        ),
        record_sets=mixed, tables=tables(),
    )
)

# 8 and 9 are a pair, and the pair is the point: two children identical in every field except
# `simulation_path`. A local screen's numbers and a platform read's numbers are not
# interchangeable (I8), and the hash is where that stops being a convention.
ERROR_FIELDS = dict(
    child_id="CHILD-0003", parent_id="PARENT-0001", child_index=2,
    correlation_id="corr-fixture-2", alpha_id=None, status="ERROR",
    quota_cost="UNKNOWN", promotion_eligible=False, resolved_at="2026-01-15T10:00:02Z",
)
CASES["error_child_remote"] = entry(
    build(
        child=ChildResult(simulation_path=SimulationPath.REMOTE_API, **ERROR_FIELDS),
        record_sets=mixed, tables=tables(),
    )
)
CASES["error_child_local"] = entry(
    build(
        child=ChildResult(simulation_path=SimulationPath.BRAINLABS_LOCAL, **ERROR_FIELDS),
        record_sets=mixed, tables=tables(),
    )
)

# 10. A different preregistration. Proves the packet is bound to the hypothesis it was
#     registered against, so the same evidence cannot be re-filed under a second prereg.
CASES["different_prereg"] = entry(
    build(record_sets=mixed, tables=tables(), prereg_id="PREREG-0002")
)

OUT = {
    "_comment": [
        "B7_EXPANDED.md §3.2: checked-in expected packet hashes (the defender fixture).",
        "Regenerated only by tests/fixtures/generate_packet_hashes.py, deliberately.",
        "",
        "Two properties are asserted against this file and neither is visible from a single",
        "packet: the hash is STABLE across runs and interpreters (I6), and it is SENSITIVE to",
        "every field that changes what the packet claims. Cases 3-7 are the sensitivity half --",
        "each changes exactly one input and must produce a different hash from case 2.",
        "",
        "The inputs live in record_sets_sample.json, so a change to the sample data changes",
        "these hashes and the diff shows both halves at once.",
        "",
        "Cases 8 and 9 differ in exactly one field, `simulation_path`, and that is deliberate:",
        "it is the pair that proves a local screen's numbers cannot pass as a platform read's.",
        "",
        "Two agreements in this file are also assertions, not oversights:",
        "  * `mixed_availability` and `mixed_availability_v2` share a packet_hash. The hash",
        "    covers what the packet CLAIMS, and `schema_version` is storage metadata; a hash",
        "    that moved with the schema version would change when nothing about the evidence",
        "    had. Their packet_ids differ, and UNIQUE(child_id, schema_version) keeps them two",
        "    rows.",
        "  * several cases share a packet_id, because a packet id is f(child_id, config_hash,",
        "    schema_version) and nothing else. That is what makes one child at one config",
        "    exactly one packet -- and it is why the HASH, not the id, is what a council verdict",
        "    cites.",
    ],
    "inputs": {
        "child_id": CHILD.child_id,
        "parent_id": CHILD.parent_id,
        "alpha_id": CHILD.alpha_id,
        "prereg_id": "PREREG-0001",
        "rule_bundle_hash": "RB-0001",
        "config_hash": "CFG-0001",
        "created_at": CREATED_AT,
        "record_sets_from": "record_sets_sample.json",
    },
    "cases": CASES,
}

path = HERE / "packet_hashes.json"
path.write_text(json.dumps(OUT, indent=2, sort_keys=False) + "\n")
print(f"wrote {path} with {len(CASES)} cases")
for name, case in CASES.items():
    print(f"  {name}: {case['packet_hash'][:16]}... id={case['packet_id'][:16]}...")
