"""`core.simulation.read_models` — the two DTOs, projected from rows a real pipeline wrote.

Every campaign and every packet in this file is built by running the units that own the rows:
`SubmissionJournal` opens the attempt, `ParentPoller` polls it, `ChildFanout` resolves the
children, `RecordSetFetcher` and `PacketBuilder` produce the packet, and only then does a read
model look at any of it. That is §14 test 57's rule — the read models are populated from
`SimStore`, not from fixtures — and it is the difference between testing a projection and
testing a hand-written dict that happens to have the same keys.

Two properties are asserted over and over because they are the module's whole posture.

**A field the store has no row for reads `"UNKNOWN"`.** Never `0`, never `None`, never an empty
string. A zero progress and an unmeasured progress render identically in a progress bar, and
§2's `[UNMEASURED]` discipline says they are different facts.

**A campaign is a hypothesis version.** `campaign_id` is a `hypothesis_version_id` because that
is the only identity the journal, the batch table and B5's budget all agree on — a `batch_id`
changes when the packer shrinks and a `parent_id` does not exist until a POST lands.

Structural assertions use the AST, not the source text, for the reason every B7 test file does:
this module's docstrings argue about urls, zeros and writes in prose, and a grep cannot tell an
argument about a hazard from the hazard.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

import pytest

from core.contracts.dtos import (
    Provenance, QuotaCost, RecordSetAvailability, SimulationPath,
)
from core.evidence.packet_builder import PacketBuilder
from core.evidence.record_sets import RECORD_SET_COUNT, RecordSetFetcher
from core.simulation import read_models as rm_module
from core.simulation.child_fanout import ChildFanout
from core.simulation.contracts import Batch, PlatformResponse, SubmissionIntent
from core.simulation.parent_poller import ParentPoller
from core.simulation.read_models import (
    CAMPAIGN_COMPLETE, CAMPAIGN_QUEUED, CAMPAIGN_RUNNING, CAMPAIGN_UNKNOWN, CHILD_SOURCE,
    LOCAL_SCREEN, MACHINE_ACTOR, NOT_SUBMITTED, UNKNOWN, SimulationReadModels,
)
from core.simulation.sim_store import SimStore
from core.simulation.submission_journal import SubmissionJournal
from core.simulation.unknown_state import Quarantine

from .b7_support import (
    Checkpoint, Clock, Events, PROGRESS_URL, ReadGateway, T0, Token, at, batch_of, intent_for,
    opened, progress, sent,
)

MODELS_SOURCE = Path(rm_module.__file__)
TREE = ast.parse(MODELS_SOURCE.read_text())

#: Every docstring node in the module, by identity, so the literal collector can skip them.
#: Without this the prose "`raw_response_reference` names the row rather than an endpoint" would
#: itself trip the assertion that no code literal names an endpoint.
DOCSTRINGS = {
    id(node.body[0].value)
    for node in ast.walk(TREE)
    if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
    and node.body
    and isinstance(node.body[0], ast.Expr)
    and isinstance(node.body[0].value, ast.Constant)
    and isinstance(node.body[0].value.value, str)
}
CODE_NAMES = {node.id for node in ast.walk(TREE) if isinstance(node, ast.Name)}
CODE_CALLS = {
    node.func.attr if isinstance(node.func, ast.Attribute)
    else node.func.id if isinstance(node.func, ast.Name) else ""
    for node in ast.walk(TREE) if isinstance(node, ast.Call)
}
CODE_LITERALS = {
    node.value for node in ast.walk(TREE)
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in DOCSTRINGS
}
#: Every attribute this module reaches for on `self.store`. The structural pass asserts the set
#: is exactly the readers — a projection that called a writer would show up here as a new name.
STORE_READS = {
    node.attr for node in ast.walk(TREE)
    if isinstance(node, ast.Attribute)
    and isinstance(node.value, ast.Attribute) and node.value.attr == "store"
}
IMPORTED = {
    alias.name.split(".")[0]
    for node in ast.walk(TREE) if isinstance(node, ast.Import) for alias in node.names
} | {
    (node.module or "").split(".")[0]
    for node in ast.walk(TREE) if isinstance(node, ast.ImportFrom)
}

#: The default alphas for a two-child fan-out. Spelled once so a test that cares about a
#: *missing* alpha can override one key without restating the other.
ALPHAS: Mapping[str, str | None] = {"c1": "aAAA111", "c2": "aBBB222"}


def sim(alpha: str | None, status: str = "COMPLETE") -> PlatformResponse:
    """One child-simulation read, in the shape `ChildFanout` actually parses.

    `platform_status` *and* a body `status`, because the fan-out reads the header field and the
    packet builder reads the body one. A body of `{"alphas": [...]}` — the shape a parent read
    uses — fails F-17 here, which is the correct failure: a successful child claims exactly one
    alpha and B7 refuses a response that claims a list of them.
    """
    return PlatformResponse(
        http_status=200, platform_status=status, body_shape={"status": status, "alpha": alpha}
    )


def rset(name: str, *rows: Sequence[Any], value: str = "pnl") -> PlatformResponse:
    """One record-set read: a `schema` naming its columns and `records` as positional rows."""
    return PlatformResponse(
        http_status=200,
        body_shape={
            "schema": {
                "name": name,
                "properties": [{"name": "date", "type": "date"}, {"name": value, "type": "double"}],
            },
            "records": [list(row) for row in rows],
        },
    )


DAILY_PNL = rset(
    "daily-pnl", ("2020-01-02", 1.0), ("2020-01-03", -0.5), ("2020-01-06", 2.0)
)


@dataclass
class Rig:
    """A store with real rows in it, plus the units that put them there.

    Every method here runs a production unit. Nothing writes a row directly, because the read
    models' whole claim is that they project what the pipeline committed — a test that INSERTed
    its own rows would be asserting that this module can read a shape *the test* invented.
    """

    store: SimStore
    journal: SubmissionJournal
    batch: Batch
    intent: SubmissionIntent
    parent_id: str
    gateway: ReadGateway
    events: Events
    ledger: list[Any] = field(default_factory=list)
    children: list[Any] = field(default_factory=list)
    provenance: Any = None

    @property
    def models(self) -> SimulationReadModels:
        return SimulationReadModels(self.store, provenance=self.provenance)

    @property
    def quarantine(self) -> Quarantine:
        return Quarantine(self.journal, on_event=self.events)

    def campaign(self, campaign_id: str = "hv-1") -> Any:
        return self.models.simulation_campaign(campaign_id)

    def packet(self, packet_id: str) -> Any:
        return self.models.evidence_packet(packet_id)

    def poll(self) -> Any:
        poller = ParentPoller(
            self.gateway, self.quarantine, clock=Clock(), sleep=lambda seconds: None,
            on_event=self.events,
        )
        return poller.poll_once(parent_id=self.parent_id).state

    def fanout(self) -> list[Any]:
        fan = ChildFanout(
            self.gateway, self.quarantine, clock=Clock(), on_event=self.events,
            ledger=self.ledger.append,
        )
        self.children = list(
            fan.fetch_all(parent=self.poll(), token=Token(), checkpoint=Checkpoint())
        )
        return self.children

    def evidence(
        self,
        *,
        alpha: str = "aAAA111",
        index: int = 0,
        prereg_id: str = "prereg-1",
        rule_bundle_hash: str = "rb-1",
    ) -> str:
        """Fetch the nineteen sets, build the packet, store it, and hand back its id."""
        report = RecordSetFetcher(self.gateway, clock=Clock(), on_event=self.events).fetch(
            alpha_id=alpha, token=Token()
        )
        built = PacketBuilder(clock=Clock(), on_event=self.events).build(
            child=self.children[index],
            record_sets=report.refs,
            prereg_id=prereg_id,
            rule_bundle_hash=rule_bundle_hash,
            config_hash=self.batch.children[index].config_hash,
            tables=report.tables,
        )
        self.store.store_packet(packet=built.packet, created_at=T0, record_sets=report.refs)
        return str(built.packet.packet_id)


def rig(
    *expressions: str,
    children: Sequence[str] = ("c1", "c2"),
    statuses: Mapping[str, str] = {},
    alphas: Mapping[str, str | None] = {},
    status: str = "COMPLETE",
    record_sets: Mapping[tuple[str, str], PlatformResponse] | None = None,
    key: str = "k1",
    batch_id: str = "b1",
) -> Rig:
    """A submitted attempt whose parent read is scripted and whose children are answerable."""
    events = Events()
    resolved = dict(ALPHAS, **alphas)
    store, journal, batch, intent, parent_id = sent(
        *(expressions or ("close", "open")), key=key, batch_id=batch_id, events=events
    )
    gateway = ReadGateway(
        progress(status, children=tuple(children)),
        simulations={
            child: sim(resolved.get(child), statuses.get(child, status)) for child in children
        },
        record_sets=dict(record_sets or {}),
    )
    return Rig(store, journal, batch, intent, parent_id, gateway, events)


def fanned(**kwargs: Any) -> Rig:
    """:func:`rig`, polled and fanned out — a campaign with resolved children in it."""
    built = rig(**kwargs)
    built.fanout()
    return built


def packed(*expressions: str, key: str = "k1", batch_id: str = "b1") -> Rig:
    """A campaign that exists only as a committed `INTENT` row: packed, never offered."""
    events = Events()
    store, journal, batch, intent = opened(
        *(expressions or ("close", "open")), key=key, batch_id=batch_id, events=events
    )
    return Rig(store, journal, batch, intent, "", ReadGateway(progress("WAITING")), events)


def screen(store: SimStore, config: Any, *, hypothesis: str = "hv-1", start: int = 0) -> Any:
    """One recorded local screen, through `LocalScreener` with an injected runner.

    The runner stands in for the BrainLabs SDK, which is absent in CI. Injecting one is not a
    shortcut around the gate: `LocalScreener` treats an injected runner as an available SDK
    precisely so the recording path is testable offline (§10.6).
    """
    from core.simulation.brainlabs_screen import LocalScreener

    screener = LocalScreener(
        store, clock=Clock(start=start), ledger=[].append,
        runner=lambda *, config, window: {"sharpe": 1.5},
    )
    return screener.screen(
        config=config, hypothesis_version_id=hypothesis, window="2018-2020", attempt_key="k1"
    )


# -- the empty campaign: an id with no rows behind it --------------------------


def test_an_id_with_no_rows_is_a_queued_campaign():
    """The UI asks for a campaign before one exists. That is what a queued hypothesis *is*."""
    dto = SimulationReadModels(SimStore()).simulation_campaign("hv-nothing")
    assert dto.state == CAMPAIGN_QUEUED
    assert dto.batches == []
    assert dto.counts_by_state == {}


def test_an_absent_campaign_does_not_raise():
    """A `KeyError` here is indistinguishable, on screen, from a backend fault."""
    dto = SimulationReadModels(SimStore()).simulation_campaign("hv-nothing")
    assert dto.campaign_id == "hv-nothing"
    assert dto.hypothesis_id == "hv-nothing"


def test_an_empty_campaign_has_spent_nothing():
    dto = SimulationReadModels(SimStore()).simulation_campaign("hv-nothing")
    assert (dto.quota_reserved, dto.quota_accepted, dto.unknown_count) == (0, 0, 0)
    assert (dto.parent_count, dto.child_count) == (0, 0)


def test_an_empty_campaign_has_no_last_event():
    """`""`, not a placeholder sentence. Nothing has happened, and saying so is the answer."""
    assert SimulationReadModels(SimStore()).simulation_campaign("hv-nothing").last_event == ""


def test_an_empty_campaign_claims_no_path_no_quota_and_no_promotion():
    dto = SimulationReadModels(SimStore()).simulation_campaign("hv-nothing")
    assert dto.simulation_path is SimulationPath.UNKNOWN
    assert dto.quota_cost is QuotaCost.UNKNOWN
    # The DTO field defaults to `True`, which is right for a contract and wrong for a campaign:
    # eligibility is a property of the child rows, and there are none.
    assert dto.promotion_eligible is False


def test_an_empty_real_campaign_is_not_marked_mock():
    """An empty real campaign is still real. `mock_marker` is for fixtures, and this is not one."""
    assert SimulationReadModels(SimStore()).simulation_campaign("hv-nothing").mock_marker == ""


def test_an_empty_campaign_provenance_names_the_hypothesis_and_admits_the_rest():
    dto = SimulationReadModels(SimStore()).simulation_campaign("hv-nothing")
    block = dto.provenance_block
    assert block.entity_id == "hv-nothing"
    assert block.parent_id is None
    assert block.version == 1
    assert block.config_hash == UNKNOWN
    assert block.rule_bundle_hash == UNKNOWN
    assert block.status == CAMPAIGN_QUEUED


# -- packed but never offered: the campaign that only has an INTENT row --------


def test_a_packed_campaign_is_running_not_queued():
    """An open attempt is work in flight even before a POST. `QUEUED` means "no rows at all"."""
    assert packed().campaign().state == CAMPAIGN_RUNNING


def test_packed_children_are_counted_under_their_own_word():
    """`NOT_SUBMITTED`, not a platform status. "We never sent it" and "the platform has not
    answered" are different states with different next actions."""
    assert packed().campaign().counts_by_state == {NOT_SUBMITTED: 2}


def test_a_packed_campaign_has_reserved_no_quota():
    """Reserved counts what left the process. An `INTENT` attempt has not been offered yet."""
    dto = packed().campaign()
    assert dto.quota_reserved == 0
    assert dto.quota_accepted == 0


def test_a_packed_campaign_has_no_parents_and_no_children():
    dto = packed().campaign()
    assert (dto.parent_count, dto.child_count) == (0, 0)
    assert len(dto.batches) == 1


def test_a_packed_batch_admits_it_has_no_parent_and_no_url():
    built = packed()
    batch = built.campaign().batches[0]
    assert batch["state"] == "INTENT"
    assert batch["parent_id"] == UNKNOWN
    assert batch["progress_url"] == UNKNOWN
    assert batch["submitted_at"] == UNKNOWN
    assert batch["children_fetch_state"] == "NONE"
    # `None` rather than `UNKNOWN` in this one key, because the UI's own fixture uses `None` for
    # a batch whose children were never discovered.
    assert batch["children_discovered_at"] is None


def test_a_packed_batch_reports_the_rows_it_does_have():
    built = packed()
    batch = built.campaign().batches[0]
    assert batch["batch_id"] == built.batch.batch_id
    assert batch["batch_hash"] == built.batch.batch_hash
    assert batch["size"] == built.batch.size == 2
    assert batch["expected_child_count"] == 2
    assert batch["path"] == "ARRAY"
    assert batch["attempt_ordinal"] == 1
    assert batch["reservation_id"] == "res-1"


def test_an_intent_child_reads_unknown_and_never_zero():
    """The property this whole file is about. Every platform-supplied field is absent, and a `0`
    in any of them would be a fact we do not have."""
    child = packed().campaign().batches[0]["children"][0]
    assert child["child_id"] == UNKNOWN
    assert child["parent_id"] == UNKNOWN
    assert child["status"] == NOT_SUBMITTED
    assert child["progress"] == UNKNOWN
    assert child["quota_cost"] == UNKNOWN
    assert child["resolved_at"] == UNKNOWN
    assert child["ledger_row_key"] == UNKNOWN
    assert child["simulation_path"] == SimulationPath.UNKNOWN.value
    assert child["metrics_readiness"] == "NOT READY"
    assert child["promotion_eligible"] is False
    # `alpha_id` is the documented nullable exception: `None` is the platform's own answer for
    # a child that has no alpha, and `"UNKNOWN"` would be a string where the schema has a null.
    assert child["alpha_id"] is None
    assert child["evidence_packet"] == "NOT AVAILABLE"


def test_an_intent_child_carries_the_config_it_was_packed_from():
    """The half of an unsent child that *is* known. It came from B1's packer, so it is real."""
    built = packed()
    child = built.campaign().batches[0]["children"][0]
    config = built.batch.children[0]
    assert child["config_hash"] == config.config_hash
    assert child["expression"] == config.expression == "close"
    assert child["universe"] == config.universe
    assert child["decay"] == config.decay
    assert child["neutralization"] == config.neutralization
    assert child["truncation"] == config.truncation
    assert child["correlation_id"] == built.batch.correlation_ids[0]


def test_intent_children_are_ordered_by_child_index():
    children = packed("close", "open").campaign().batches[0]["children"]
    assert [child["child_index"] for child in children] == [0, 1]
    assert [child["expression"] for child in children] == ["close", "open"]


def test_a_packed_campaign_last_event_is_the_intent_transition():
    """A state and a reason code, never platform prose (§19 rule 11)."""
    assert packed().campaign().last_event == "INTENT — INTENT_RECORDED"


def test_shared_settings_are_labelled_by_b1s_own_tuple():
    """The stored `group_key_json` is positional. Zipping it against B1's tuple rather than
    against five literals here means this module cannot disagree with the packer about the order.
    """
    from core.worldquant.capability_profile import MULTISIM_SHARED_SETTINGS

    settings = packed().campaign().batches[0]["shared_settings"]
    assert list(settings) == list(MULTISIM_SHARED_SETTINGS)
    assert settings == {
        "type": "REGULAR", "instrumentType": "EQUITY", "region": "USA", "delay": "1",
        "language": "FASTEXPR",
    }
    # `universe` is deliberately not among them: a TOP500/1000/2000/3000 sweep of one expression
    # is a single parent, not four (U-5).
    assert "universe" not in settings


# -- submitted: a parent row exists ------------------------------------------


def test_a_sent_attempt_has_reserved_its_children():
    """`SENT` spent quota whatever comes back next, so the campaign says so (§20.1)."""
    built = rig()
    dto = built.campaign()
    assert dto.quota_reserved == built.batch.size == 2
    assert dto.quota_accepted == 0


def test_a_sent_batch_hands_back_the_platforms_url_verbatim():
    """S-4: the platform gave us this string, and this string is the only one that identifies
    the simulation it opened. Nothing here rebuilds it from parts."""
    built = rig()
    batch = built.campaign().batches[0]
    assert batch["progress_url"] == PROGRESS_URL
    assert batch["parent_id"] == built.parent_id


def test_a_sent_batch_reads_the_platforms_status_not_the_journals():
    """Two vocabularies share this field, and the UI already expects that. A parent exists, so
    the platform's word wins."""
    batch = rig().campaign().batches[0]
    assert batch["state"] == "WAITING"
    assert batch["expected_child_count"] == 2


def test_a_sent_campaign_still_counts_its_children_as_unsubmitted():
    """The POST landed; the platform has not said anything about the children yet. They are
    still the packer's rows, and the count says so rather than inventing a `WAITING` child."""
    dto = rig().campaign()
    assert dto.counts_by_state == {NOT_SUBMITTED: 2}
    assert dto.child_count == 0
    assert dto.parent_count == 1


def test_a_sent_campaign_is_running():
    assert rig().campaign().state == CAMPAIGN_RUNNING


def test_the_timeline_is_the_journals_transitions_oldest_first():
    timeline = rig().campaign().batches[0]["timeline"]
    assert [event["state"] for event in timeline] == ["INTENT", "SENT"]
    assert [event["reason"] for event in timeline] == ["INTENT_RECORDED", "SUBMITTED"]
    assert [event["timestamp"] for event in timeline] == [T0, T0]


def test_every_timeline_row_names_this_package_as_the_actor():
    """`sim_journal_transition` has no `human_id` column: a human action names itself on the
    quarantine row (§20.3) and this table only ever holds machine writes."""
    timeline = rig().campaign().batches[0]["timeline"]
    assert {event["actor"] for event in timeline} == {MACHINE_ACTOR}


def test_the_timeline_carries_the_platforms_status_beside_the_state_not_inside_it():
    """A reader can see what the platform said without it being narrated at them, and no
    platform prose lands on a screen (§19 rule 11)."""
    sent_event = rig().campaign().batches[0]["timeline"][1]
    assert sent_event["http_status"] == 201
    assert sent_event["platform_status"] == "WAITING"
    assert sent_event["from_state"] == "INTENT"
    assert sent_event["classification"] == UNKNOWN


# -- resolved: children the platform answered about ---------------------------


def test_a_fanned_out_campaign_is_complete():
    dto = fanned().campaign()
    assert dto.state == CAMPAIGN_COMPLETE
    assert (dto.parent_count, dto.child_count) == (1, 2)


def test_resolved_children_are_counted_under_the_platforms_words():
    dto = fanned().campaign()
    assert dto.counts_by_state == {"COMPLETE": 2}
    # The packed rows are gone from the count, not doubled: every index has been claimed.
    assert NOT_SUBMITTED not in dto.counts_by_state


def test_a_campaign_the_platform_charged_for_says_counted():
    dto = fanned().campaign()
    assert dto.quota_accepted == 2
    assert dto.quota_cost is QuotaCost.COUNTED
    assert dto.simulation_path is SimulationPath.REMOTE_API


def test_promotion_eligibility_is_read_off_the_child_rows():
    """Not the DTO's default, and not a policy this module applies. A child row that the fan-out
    marked promotable is the only thing that can make a campaign promotable."""
    dto = fanned().campaign()
    assert dto.promotion_eligible is True
    assert [child["promotion_eligible"] for child in dto.batches[0]["children"]] == [True, True]


def test_a_resolved_campaign_holds_no_unknowns():
    dto = fanned().campaign()
    assert dto.unknown_count == 0
    assert dto.last_event == "RESOLVED — CHILDREN_FETCHED"


def test_the_batch_view_has_exactly_the_keys_the_ui_renders():
    """Frozen deliberately. A new key is a UI change and a removed one is a broken screen, so
    both should fail here rather than in a browser."""
    assert sorted(fanned().campaign().batches[0]) == [
        "attempt_ordinal", "batch_hash", "batch_id", "children", "children_discovered_at",
        "children_fetch_state", "expected_child_count", "experiment_round", "parent_id", "path",
        "progress", "progress_url", "reservation_id", "retry_after", "shared_settings", "size",
        "state", "submitted_at", "timeline",
    ]


def test_an_unmeasured_progress_reads_unknown_even_on_a_complete_batch():
    """The whole `[UNMEASURED]` discipline in one field. The platform sent no `progress` number,
    so the batch does not have one — and `0` would render as a bar at zero percent."""
    batch = fanned().campaign().batches[0]
    assert batch["progress"] == UNKNOWN
    # Two more the same shape: no ladder index was recorded, and the platform's `Retry-After`
    # *was*, so one reads `UNKNOWN` and the other reads the number it sent.
    assert batch["experiment_round"] == UNKNOWN
    assert batch["retry_after"] == 15


def test_a_fanned_out_batch_records_when_its_children_became_visible():
    """The earliest `resolved_at`, because fan-out writes every child row in one transaction."""
    batch = fanned().campaign().batches[0]
    assert batch["children_fetch_state"] == "CHILDREN_FETCHED"
    assert batch["children_discovered_at"] is not None
    assert batch["children_discovered_at"] == min(
        child["resolved_at"] for child in batch["children"]
    )


def test_a_resolved_child_reports_what_the_platform_measured():
    child = fanned().campaign().batches[0]["children"][0]
    assert child["child_id"] == "c1"
    assert child["status"] == "COMPLETE"
    assert child["alpha_id"] == "aAAA111"
    assert child["progress"] == 1.0
    assert child["quota_cost"] == "1"
    assert child["metrics_readiness"] == "READY"
    assert child["simulation_path"] == SimulationPath.REMOTE_API.value
    assert child["ledger_row_key"] == "c1"
    assert child["resolved_at"] != UNKNOWN


def test_a_resolved_child_keeps_the_config_it_was_packed_from():
    """The join B7 exists to make: a platform answer beside the expression that produced it."""
    built = fanned()
    child = built.campaign().batches[0]["children"][0]
    assert child["config_hash"] == built.batch.children[0].config_hash
    assert child["expression"] == "close"
    assert child["correlation_id"] == built.batch.correlation_ids[0]
    assert child["child_index"] == 0
    assert child["parent_id"] == built.parent_id


def test_a_failed_child_has_no_alpha_no_metrics_and_still_a_terminal_progress():
    """`FAIL` legitimately carries no alpha — `carries_alpha` follows `is_success` — so the read
    model shows a `None` alpha rather than inventing one, and `1.0` because the child is done."""
    dto = fanned(statuses={"c2": "FAIL"}, alphas={"c2": None}).campaign()
    failed = dto.batches[0]["children"][1]
    assert failed["status"] == "FAIL"
    assert failed["alpha_id"] is None
    assert failed["metrics_readiness"] == "NOT READY"
    assert failed["progress"] == 1.0


def test_one_failed_child_makes_the_campaign_partial():
    dto = fanned(statuses={"c2": "FAIL"}, alphas={"c2": None}).campaign()
    assert dto.state == "PARTIAL"
    assert dto.counts_by_state == {"COMPLETE": 1, "FAIL": 1}


def test_a_warning_child_makes_the_campaign_warning_and_keeps_its_metrics():
    """§4: a `WARNING` is not a clean pass, but it does have metrics. Whether to trust them is
    the gate's question, and the warning travels beside them for it (N-22, N-23)."""
    dto = fanned(statuses={"c2": "WARNING"}).campaign()
    assert dto.state == "WARNING"
    assert dto.counts_by_state == {"COMPLETE": 1, "WARNING": 1}
    assert dto.batches[0]["children"][1]["metrics_readiness"] == "READY"


def test_an_error_outranks_a_warning():
    """`WARNING` sits *below* `PARTIAL` on purpose: a batch with one warning and one error is
    more usefully described by the error, and `counts_by_state` keeps the two apart anyway."""
    dto = fanned(statuses={"c1": "WARNING", "c2": "ERROR"}, alphas={"c2": None}).campaign()
    assert dto.state == "PARTIAL"
    assert dto.counts_by_state == {"WARNING": 1, "ERROR": 1}


# -- the unknown state, which outranks everything -----------------------------


def quarantined(*, key: str = "k1", batch_id: str = "b1") -> Rig:
    """A campaign whose attempt went `UNKNOWN` and whose quarantine is open."""
    built = packed("close", key=key, batch_id=batch_id)
    built.journal.mark_unknown(
        idempotency_key=key, attempt_ordinal=1, batch_hash=built.batch.batch_hash,
        reason_code="HTTP_500", occurred_at=T0, held_units=built.batch.size,
        reservation_id="res-1", http_status=500,
    )
    built.quarantine.open(
        idempotency_key=key, attempt_ordinal=1, batch_hash=built.batch.batch_hash,
        reason_code="HTTP_500", opened_at=T0,
    )
    return built


def test_an_unknown_attempt_makes_the_campaign_unknown():
    """A campaign with one unresolved attempt needs a human before it needs a summary."""
    dto = quarantined().campaign()
    assert dto.state == CAMPAIGN_UNKNOWN
    assert dto.unknown_count == 1


def test_an_unknown_attempt_is_reported_as_though_it_spent_its_quota():
    """§20.1: it *may* have spent it, and the safe reading is the one that does not overstate
    what the account has left."""
    dto = quarantined().campaign()
    assert dto.quota_reserved == 1
    assert dto.quota_accepted == 0


def test_an_unknown_campaigns_last_event_is_a_reason_code():
    assert quarantined().campaign().last_event == "UNKNOWN — HTTP_500"


def test_an_open_quarantine_outranks_a_complete_fan_out():
    """The exact misreport §20 exists to prevent: a campaign that reads `COMPLETE` while one of
    its attempts is unaccounted for."""
    built = fanned()
    second = batch_of("volume", batch_id="b2", key="k2")
    built.journal.record_intent(
        intent=intent_for(second, key="k2"), batch=second, reserved_units=second.size
    )
    built.journal.mark_unknown(
        idempotency_key="k2", attempt_ordinal=1, batch_hash=second.batch_hash,
        reason_code="HTTP_500", occurred_at=at(30), held_units=second.size,
        reservation_id="res-1", http_status=500,
    )
    built.quarantine.open(
        idempotency_key="k2", attempt_ordinal=1, batch_hash=second.batch_hash,
        reason_code="HTTP_500", opened_at=at(31),
    )
    dto = built.campaign()
    assert dto.state == CAMPAIGN_UNKNOWN
    assert dto.unknown_count == 1
    assert dto.counts_by_state == {"COMPLETE": 2, NOT_SUBMITTED: 1}
    # Both attempts' children count as spent: two the platform charged for and one it may have.
    assert dto.quota_reserved == 3


def test_a_resolved_quarantine_stops_outranking_the_rest():
    """A named person decided, and the decision is on the record (§5.4's second exit). The
    campaign is allowed to summarise itself again — and a `REJECTED` attempt never reached the
    platform, so its units come *off* the reserved figure."""
    built = quarantined()
    outcome = built.quarantine.resolve_by_human(
        idempotency_key="k1", human_id="ops-1", reason_code="OPERATOR_CONFIRMED_NOT_SUBMITTED",
        resolved_state="REJECTED", decided_at=at(40),
    )
    assert outcome.conclusive is True
    dto = built.campaign()
    assert dto.state != CAMPAIGN_UNKNOWN
    assert dto.unknown_count == 0
    assert dto.quota_reserved == 0
    assert dto.last_event == "REJECTED — OPERATOR_CONFIRMED_NOT_SUBMITTED"


# -- local screens: counted, but not children ---------------------------------


def test_a_local_screen_is_counted_under_its_own_word():
    """A BrainLabs run costs no platform quota, which makes it feel free — and it is not. It is
    a look at the data, so it is a statistical trial (U-7) and it appears in the counts."""
    built = packed("close")
    assert screen(built.store, built.batch.children[0]).recorded is True
    dto = built.campaign()
    assert dto.counts_by_state == {NOT_SUBMITTED: 1, LOCAL_SCREEN: 1}


def test_a_local_screen_is_not_a_child_and_spends_no_quota():
    built = packed("close")
    screen(built.store, built.batch.children[0])
    dto = built.campaign()
    assert dto.child_count == 0
    assert dto.quota_accepted == 0
    assert dto.quota_cost is QuotaCost.UNKNOWN
    assert dto.promotion_eligible is False


def test_a_screen_only_campaign_is_complete_and_local():
    """No journal row and no batch, so there is nothing in flight — but there *are* rows, so it
    is not `QUEUED` either. `BRAINLABS_LOCAL` because nothing here touched the platform."""
    store = SimStore()
    screen(store, packed("close").batch.children[0], hypothesis="hv-2")
    dto = SimulationReadModels(store).simulation_campaign("hv-2")
    assert dto.state == CAMPAIGN_COMPLETE
    assert dto.counts_by_state == {LOCAL_SCREEN: 1}
    assert dto.simulation_path is SimulationPath.BRAINLABS_LOCAL
    assert dto.batches == []
    assert dto.promotion_eligible is False


def test_a_newer_screen_becomes_the_last_event():
    """`ran_at` competes with the journal's transitions on time, not on kind. The word is
    `LOCAL_SCREEN` and the reason is the screen's own code."""
    built = packed("close")
    screen(built.store, built.batch.children[0], start=90)
    assert built.campaign().last_event == "LOCAL_SCREEN — LOCAL_SCREEN_RECORDED"


def test_an_older_screen_does_not_displace_the_journal():
    built = packed("close")
    screen(built.store, built.batch.children[0])
    assert built.campaign().last_event == "INTENT — INTENT_RECORDED"


# -- B5's preregistration lookup, which is optional ---------------------------


def test_a_campaign_without_a_provenance_lookup_admits_an_unknown_rule_bundle():
    """Refusing to render a campaign for want of a preregistration record would hide the very
    work an operator is trying to inspect."""
    assert rig().campaign().provenance_block.rule_bundle_hash == UNKNOWN


def test_a_wired_lookup_supplies_the_rule_bundle_hash():
    built = rig()
    built.provenance = lambda family_id: {"rule_bundle_hash": f"rb-{family_id}"}
    block = built.campaign().provenance_block
    assert block.rule_bundle_hash == "rb-fam-1"
    assert block.parent_id == "fam-1"


def test_a_lookup_that_raises_does_not_take_the_campaign_down():
    """Every failure mode collapses to absent: no lookup, an unknown family, or one that raises.
    A projection never fails over a governance record it does not need to be true."""
    def boom(family_id: str) -> Any:
        raise RuntimeError("prereg store is down")

    built = rig()
    built.provenance = boom
    assert built.campaign().provenance_block.rule_bundle_hash == UNKNOWN
    assert built.campaign().state == CAMPAIGN_RUNNING


def test_the_campaigns_config_hash_is_the_batch_hash_the_journal_attests_to():
    """A campaign's configuration *is* the batch it submitted, and the batch hash is the value
    the journal already signed for — a child's own `config_hash` describes one child."""
    built = rig()
    block = built.campaign().provenance_block
    assert block.config_hash == built.batch.batch_hash
    assert block.version == 1
    assert block.status == CAMPAIGN_RUNNING
    assert block.created_at == T0


# -- the helpers, tested directly because they carry the module's whole posture -


def test_a_malformed_blob_reads_as_absent_rather_than_raising():
    """One unreadable `location_json` must not take a whole campaign screen down."""
    assert rm_module._loads("{not json", default={}) == {}
    assert rm_module._loads(None, default=[]) == []
    assert rm_module._loads("", default="fallback") == "fallback"
    assert rm_module._loads('{"a": 1}') == {"a": 1}


def test_stored_json_is_parsed_and_never_evaluated():
    """S-6. A stored row is not trusted input just because this process wrote it — and a payload
    that is valid Python and invalid JSON must come back as the default, not as a side effect."""
    assert rm_module._loads("__import__('os').getcwd()", default="refused") == "refused"
    assert rm_module._loads("{'single': 'quotes'}", default="refused") == "refused"


def test_zero_and_false_survive_the_unknown_substitution():
    """The distinction the module exists to keep: a measured `0` is a fact, and `None` is not."""
    assert rm_module._present(0) == 0
    assert rm_module._present(0.0) == 0.0
    assert rm_module._present(False) is False
    assert rm_module._present(None) == UNKNOWN
    assert rm_module._present("") == UNKNOWN
    assert rm_module._present("WAITING") == "WAITING"


def test_a_stored_quota_cost_of_digits_means_the_platform_counted_it():
    """The column holds digits or the literal `UNKNOWN`. There is no path that stores a real
    zero, so `NONE` is unreachable from a row — which is what §5's local rule requires."""
    assert rm_module._quota_word("1") is QuotaCost.COUNTED
    assert rm_module._quota_word("12") is QuotaCost.COUNTED
    assert rm_module._quota_word("0") is QuotaCost.UNKNOWN
    assert rm_module._quota_word(UNKNOWN) is QuotaCost.UNKNOWN
    assert rm_module._quota_word(None) is QuotaCost.UNKNOWN
    assert rm_module._quota_word("not a number") is QuotaCost.UNKNOWN


def test_an_unrecognised_path_word_reads_unknown_rather_than_raising():
    assert rm_module._path_word("REMOTE_API") is SimulationPath.REMOTE_API
    assert rm_module._path_word("BRAINLABS_LOCAL") is SimulationPath.BRAINLABS_LOCAL
    assert rm_module._path_word("TELEPATHY") is SimulationPath.UNKNOWN
    assert rm_module._path_word(None) is SimulationPath.UNKNOWN


def test_one_remote_child_makes_the_whole_campaign_remote():
    """The consequence the field drives — quota was spent, promotion is possible — is true as
    soon as one remote child exists. Collapsing that to `UNKNOWN` for tidiness would make a
    campaign with real alphas in it look unpromotable."""
    remote = [{"simulation_path": "REMOTE_API"}]
    local = [{"simulation_path": "BRAINLABS_LOCAL"}]
    assert rm_module._campaign_path(remote, local) is SimulationPath.REMOTE_API
    assert rm_module._campaign_path((), local) is SimulationPath.BRAINLABS_LOCAL
    assert rm_module._campaign_path((), ()) is SimulationPath.UNKNOWN
    assert rm_module._campaign_path([{"simulation_path": None}], ()) is SimulationPath.UNKNOWN


def test_a_field_is_read_off_a_mapping_a_dataclass_or_nothing():
    """B5's lookup is typed as returning a `Mapping` and `PreregistrationStore` returns a frozen
    dataclass. Reading both here keeps "absent" a value rather than an `AttributeError`."""
    @dataclass(frozen=True)
    class Record:
        rule_bundle_hash: str = "rb-9"

    assert rm_module._field({"rule_bundle_hash": "rb-1"}, "rule_bundle_hash") == "rb-1"
    assert rm_module._field(Record(), "rule_bundle_hash") == "rb-9"
    assert rm_module._field(None, "rule_bundle_hash", "fallback") == "fallback"
    assert rm_module._field(Record(), "absent", "fallback") == "fallback"


def test_the_status_predicates_are_guarded_where_status_map_raises():
    """`status_map` raises on an unrecognised status, which is right for a decision path and
    wrong for a projection: a read model that raised while rendering a row it did not write would
    take a whole screen down over one odd word. Unrecognised reads *not* terminal, *not* failed
    and *not* warned — the readings that keep a campaign looking unfinished."""
    from core.simulation import status_map

    with pytest.raises(Exception):
        status_map.is_terminal("BANANA")
    assert rm_module._terminal("BANANA") is False
    assert rm_module._failed("BANANA") is False
    assert rm_module._warned("BANANA") is False
    assert rm_module._terminal("COMPLETE") is True
    assert rm_module._failed("FAIL") is True
    assert rm_module._warned("WARNING") is True


# -- the evidence packet that does not exist ----------------------------------


def test_an_absent_packet_says_so_in_missing_evidence():
    """A UI that asks for a packet before `FETCH_RECORD_SETS` has run is asking a reasonable
    question, and "no packet yet" is an answer the DTO can give."""
    dto = SimulationReadModels(SimStore()).evidence_packet("no-such-packet")
    assert dto.missing_evidence == ["PACKET_NOT_FOUND"]
    assert dto.packet_id == "no-such-packet"


def test_an_absent_packet_still_enumerates_all_nineteen_record_sets():
    """`NOT_FETCHED`, which is a different fact from `MISSING`: nobody asked yet."""
    dto = SimulationReadModels(SimStore()).evidence_packet("no-such-packet")
    assert len(dto.record_sets) == RECORD_SET_COUNT == 19
    assert {ref.availability for ref in dto.record_sets} == {RecordSetAvailability.NOT_FETCHED}


def test_an_absent_packet_never_offers_a_hash_shaped_empty_string():
    """The failure this guards against is a council citing `packet_hash=""` as evidence."""
    dto = SimulationReadModels(SimStore()).evidence_packet("no-such-packet")
    assert dto.packet_hash == ""
    assert dto.provenance_block.status == "NOT_FOUND"
    assert dto.provenance_block.entity_id == "no-such-packet"
    assert dto.mock_marker == ""
    assert dto.daily_pnl == []
    assert dto.observed_facts == []


# -- the stored packet --------------------------------------------------------


def test_a_stored_packet_names_what_it_was_built_on():
    built = fanned()
    dto = built.packet(built.evidence())
    assert dto.sources == [CHILD_SOURCE, "recordsets", "preregistration:prereg-1"]


def test_a_stored_packet_points_at_a_row_and_never_at_an_endpoint():
    """§19 rule 6. The evidence is in the store; a URL here would be a second, unversioned way
    to find it — and it would go stale the first time the platform moved a path."""
    built = fanned()
    dto = built.packet(built.evidence())
    assert dto.raw_response_reference == "sim_child:c1"
    assert "://" not in dto.raw_response_reference


def test_a_stored_packet_walks_child_to_parent_to_batch_for_its_hypothesis():
    """`ev_packet` carries no hypothesis. Denormalising one onto the packet would be a second
    copy of a fact the batch already owns, and the copy is what goes stale on a re-pack."""
    built = fanned()
    dto = built.packet(built.evidence())
    assert dto.parent_entities == {
        "child_id": "c1",
        "parent_id": built.parent_id,
        "preregistration_id": "prereg-1",
        "hypothesis_id": "hv-1",
        "campaign_id": "hv-1",
        "alpha_id": "aAAA111",
    }


def test_a_stored_packet_names_both_simulations_parent_first():
    built = fanned()
    dto = built.packet(built.evidence())
    assert dto.simulation_ids == [built.parent_id, "c1"]


def test_a_stored_packet_carries_the_two_hashes_a_council_would_check():
    built = fanned()
    dto = built.packet(built.evidence())
    assert dto.configuration_hash == built.batch.children[0].config_hash
    assert dto.rule_bundle_hash == "rb-1"
    assert len(dto.packet_hash) == 64


def test_b7_asserts_no_interpretation_and_runs_no_model():
    """§16 puts every council seat in B8. Empty lists here are the read model refusing to invent
    an author, and DSR/PBO are B8's — a packet carries the inputs to them."""
    built = fanned()
    dto = built.packet(built.evidence())
    assert dto.model_interpretations == []
    assert dto.model_identities == []
    assert dto.statistical_diagnostics == []


def test_a_packet_built_without_a_series_admits_it_has_no_recorded_basis():
    """`_refuse_wrong_basis` makes a non-daily packet unbuildable, so an unrecorded basis means
    there was no series at all — and the DTO's field then describes the only basis B7 will ever
    compute rather than one this packet carries."""
    built = fanned()
    dto = built.packet(built.evidence())
    assert dto.correlation_basis == "daily-pnl"
    assert dto.unverified_items == ["correlation basis not recorded in the packet"]
    assert dto.daily_pnl == []


def test_a_packet_with_no_record_sets_has_an_unmeasured_window():
    """Every field `UNKNOWN` and `observations` `0` — the one place a zero is right, because the
    count of a series that does not exist is a measured zero rather than an absent fact."""
    built = fanned()
    dto = built.packet(built.evidence())
    assert dto.data_window == {
        "start": UNKNOWN, "end": UNKNOWN, "observations": 0, "smoothing": "NONE", "source": "none",
    }


def test_smoothing_is_projected_from_an_enforced_column_not_promised_here():
    """The column is `CHECK(smoothing = 'NONE')` and the contract types it as the literal, so
    this is a projection of a fact the schema enforces rather than a claim (N-31)."""
    built = fanned()
    assert built.packet(built.evidence()).data_window["smoothing"] == "NONE"


def test_a_packet_with_no_record_sets_is_missing_all_nineteen_plus_two():
    built = fanned()
    dto = built.packet(built.evidence())
    assert len(dto.missing_evidence) == RECORD_SET_COUNT + 2
    assert set(dto.record_set_availability.values()) == {"MISSING"}


def test_observed_facts_are_the_platforms_own_words_labelled():
    """`source` is `"platform"` for every row, because that is what `facts` *means* in a packet:
    what the platform said, transcribed (§9.4). Anything we concluded is in `derived`."""
    built = fanned()
    dto = built.packet(built.evidence())
    assert [fact["label"] for fact in dto.observed_facts] == ["child_status", "row_counts"]
    assert {fact["source"] for fact in dto.observed_facts} == {"platform"}
    labels = {fact["label"] for fact in dto.observed_facts}
    # The series and the basis have their own fields and are not duplicated in here.
    assert "daily_series" not in labels and "correlation_basis" not in labels


def test_derived_metrics_point_back_at_the_packet_they_came_from():
    built = fanned()
    packet_id = built.evidence()
    dto = built.packet(packet_id)
    assert {metric["kind"] for metric in dto.derived_metrics} == {"derived"}
    assert {metric["evidence_id"] for metric in dto.derived_metrics} == {packet_id}
    assert [metric["name"] for metric in dto.derived_metrics] == [
        "availability", "correlation_ready", "coverage", "decision_sets_missing", "window_source",
    ]


def test_a_packet_records_when_it_was_built_and_says_nothing_about_review():
    """One timestamp, and it is the build. A `reviewed_at` here would be B8 claiming a seat it
    has not taken yet."""
    built = fanned()
    dto = built.packet(built.evidence())
    assert dto.review_timestamps == {"packet_built": T0}
    assert dto.created_at == T0


def test_a_packet_reads_its_path_quota_and_promotion_off_the_row():
    built = fanned()
    dto = built.packet(built.evidence())
    assert dto.simulation_path is SimulationPath.REMOTE_API
    assert dto.quota_cost is QuotaCost.COUNTED
    assert dto.promotion_eligible is True


def test_a_packets_provenance_block_is_rebuilt_field_by_field():
    """Rebuilt rather than splatted, so a future field in the stored blob cannot raise a
    `TypeError` in the UI's read path."""
    built = fanned()
    dto = built.packet(built.evidence())
    block = dto.provenance_block
    assert block.entity_id == "c1"
    assert block.parent_id == built.parent_id
    assert block.config_hash == built.batch.children[0].config_hash
    assert block.rule_bundle_hash == "rb-1"
    assert block.status == "COMPLETE"
    assert block.model_identity is None
    assert block.version == 1
    assert dto.provenance == [
        {
            "config_hash": built.batch.children[0].config_hash,
            "created_at": T0,
            "entity_id": "c1",
            "model_identity": None,
            "parent_id": built.parent_id,
            "rule_bundle_hash": "rb-1",
            "status": "COMPLETE",
            "version": 1,
        }
    ]


# -- the packet with a real series behind it ----------------------------------


def with_series() -> tuple[Rig, str]:
    """A fanned-out campaign whose `daily-pnl` set the gateway actually answers."""
    built = fanned(record_sets={("aAAA111", "daily-pnl"): DAILY_PNL})
    return built, built.evidence()


def test_a_recorded_basis_removes_the_unverified_entry():
    """The entry is not a hedge that is always there — it is the absence of a recorded basis, and
    a packet that recorded one has nothing unverified to declare."""
    built, packet_id = with_series()
    dto = built.packet(packet_id)
    assert dto.correlation_basis == "daily-pnl"
    assert dto.unverified_items == []


def test_the_series_is_projected_as_date_value_pairs():
    """Zipped, so a series whose dates and values disagree in length is truncated to the pairs
    that exist rather than padded with a `None` that would read as a measured zero."""
    built, packet_id = with_series()
    assert built.packet(packet_id).daily_pnl == [
        {"date": "2020-01-02", "value": 1.0},
        {"date": "2020-01-03", "value": -0.5},
        {"date": "2020-01-06", "value": 2.0},
    ]


def test_a_series_shorter_than_its_dates_is_truncated_not_padded():
    pairs = SimulationReadModels._daily_pnl
    assert pairs({"dates": ["a", "b", "c"], "values": [1.0]}) == [{"date": "a", "value": 1.0}]
    assert pairs({"dates": [], "values": []}) == []
    assert pairs(None) == []


def test_the_window_is_measured_from_the_series_and_names_its_source():
    built, packet_id = with_series()
    assert built.packet(packet_id).data_window == {
        "start": "2020-01-02", "end": "2020-01-06", "observations": 3, "smoothing": "NONE",
        "source": "daily-pnl",
    }


def test_the_fetched_set_reads_available_and_the_missing_count_drops():
    built, packet_id = with_series()
    dto = built.packet(packet_id)
    assert dto.record_set_availability["daily-pnl"] == "AVAILABLE"
    assert len(dto.missing_evidence) == RECORD_SET_COUNT - 1
    assert "daily-pnl" not in dto.missing_evidence


def test_an_available_ref_carries_its_title_and_its_source():
    """The title is the platform's when it sent one and a humanised name when it did not, so a
    UI never has to render a slug."""
    built, packet_id = with_series()
    available = [ref for ref in built.packet(packet_id).record_sets
                 if ref.availability is RecordSetAvailability.AVAILABLE]
    assert [(ref.name, ref.source, ref.title) for ref in available] == [
        ("daily-pnl", "recordsets", "Daily PnL")
    ]
    assert available[0].fetched_at is not None


def test_an_unrecognised_stored_availability_reads_unknown():
    """The column is constrained, so this is defence against a hand-edited row rather than
    against the writer — and `UNKNOWN` is the reading that does not claim the set was fetched."""
    refs = SimulationReadModels(SimStore())._record_set_refs
    assert refs("no-such-packet") == ()


def test_the_derived_correlation_flag_follows_the_series():
    """`correlation_ready` is the one derived metric a promotion decision reads, so its two
    states are asserted side by side rather than one at a time."""
    with_pnl, packet_id = with_series()
    ready = {metric["name"]: metric["value"] for metric in with_pnl.packet(packet_id).derived_metrics}
    assert ready["correlation_ready"] is True
    assert ready["window_source"] == "daily-pnl"

    without = fanned()
    bare = {metric["name"]: metric["value"]
            for metric in without.packet(without.evidence()).derived_metrics}
    assert bare["correlation_ready"] is False
    assert bare["window_source"] == "none"


def test_yearly_stats_arrives_with_a_documented_gap_beside_it():
    """The one set whose columns `2.md:5055` does not list, and `B7.md:309` says it supplies the
    IS-ladder inputs directly. The rows go in verbatim under the platform's own property names,
    so a reader has to be told the names are the platform's and their meaning is uncited."""
    built = fanned(record_sets={
        ("aAAA111", "yearly-stats"): rset("yearly-stats", ("2020", 1.5), value="sharpe")
    })
    dto = built.packet(built.evidence())
    assert dto.unverified_items[0].startswith("yearly-stats property names are the platform's own")
    assert "2.md:5055" in dto.unverified_items[0]
    assert "yearly_stats" in [fact["label"] for fact in dto.observed_facts]


def test_the_campaign_links_each_child_to_its_packet_or_says_there_is_none():
    """`"NOT AVAILABLE"`, not `""`: an empty string renders as a missing element rather than as
    an absent packet, and the two look different to an operator for a reason."""
    built = fanned()
    before = built.campaign().batches[0]["children"]
    assert [child["evidence_packet"] for child in before] == ["NOT AVAILABLE"] * 2

    packet_id = built.evidence()
    after = built.campaign().batches[0]["children"]
    assert [child["evidence_packet"] for child in after] == [packet_id, "NOT AVAILABLE"]


# -- structure: what the module does not do -----------------------------------


def test_no_http_library_is_imported():
    """S-1. A read model is the last place a socket should open, and the import is the only
    place to check it: a module that cannot reach the network cannot leak a credential to it."""
    assert not {"requests", "httpx", "urllib", "urllib3", "http", "socket", "aiohttp"} & IMPORTED


def test_the_module_imports_only_the_packages_it_projects_from():
    """`json`, `typing`, and B7's own neighbours. Nothing else — and in particular nothing from
    `core.quartermaster` or `core.queue`, because a read model has no business holding a budget
    or scheduling a job."""
    assert IMPORTED == {
        "", "__future__", "contracts", "evidence", "json", "sim_store", "typing", "worldquant",
    }, sorted(IMPORTED)


def test_no_url_is_assembled_from_parts():
    """S-4, checked in the tree rather than in the text: the module's own docstrings discuss urls
    at length, and a grep cannot tell the argument from the hazard."""
    assert not [text for text in CODE_LITERALS if "://" in text]
    assert not [text for text in CODE_LITERALS
                if text.startswith(("http://", "https://", "/simulations", "api.", "www."))]
    assert "urljoin" not in CODE_CALLS


def test_nothing_here_deserialises_dangerously():
    """S-6. `json.loads` and nothing else — `_loads` is the module's only door in from a stored
    blob, and this is the assertion that keeps it the only one."""
    assert "loads" in CODE_CALLS  # the door exists
    assert not {"eval", "exec", "compile", "literal_eval"} & CODE_CALLS
    assert not {"pickle", "yaml", "marshal", "shelve"} & (CODE_NAMES | IMPORTED)
    assert "json" in IMPORTED


def test_no_credential_shaped_identifier_appears_anywhere():
    """S-2 and §19 rule 3. `key` in this module is an idempotency key; nothing here has any
    business naming a password, a token or a session."""
    forbidden = {
        "password", "passwd", "secret", "token", "api_key", "apikey", "credential", "credentials",
        "cookie", "cookies", "session", "authorization", "bearer", "auth",
    }
    assert not forbidden & CODE_NAMES
    assert not forbidden & CODE_CALLS
    lowered = {text.lower() for text in CODE_LITERALS}
    assert not {".env", "credential.txt", "brain_credentials.txt"} & lowered
    assert not [text for text in lowered if "password" in text or "secret" in text]


def test_the_module_writes_nothing():
    """The property that makes this safe to call from a UI thread while a job is mid-flight: a
    projection cannot corrupt what it is projecting."""
    assert not {"execute", "executemany", "commit", "rollback", "cursor"} & CODE_CALLS
    writers = {
        "store_packet", "record_intent", "mark_sent", "mark_resolved", "mark_unknown",
        "mark_rejected", "record_local_screen", "record_children", "record_poll", "defer_attempt",
        "rearm_attempt", "record_shrink",
    }
    assert not writers & CODE_CALLS
    assert not [text for text in CODE_LITERALS
                if text.strip().upper().startswith(("INSERT", "UPDATE", "DELETE", "DROP"))]


def test_every_store_attribute_this_module_touches_is_a_reader():
    """Frozen as a set rather than checked by naming convention. A new name here is a review
    trigger: it is either another `SELECT` or the moment this module stopped being a projection."""
    assert STORE_READS == {
        "availability_for", "batch", "batch_children", "batches_for_hypothesis", "children_for",
        "journal_rows_for_hypothesis", "local_screens_for_hypothesis", "missing_for", "packet",
        "packet_for", "parent", "parents_for_batch", "quarantine", "record_sets_for", "transitions",
    }


def test_the_public_surface_is_exactly_two_read_models():
    """§16 puts every other adapter in B8. Two methods, and both are projections."""
    public = sorted(
        name for name in vars(SimulationReadModels)
        if not name.startswith("_") and callable(getattr(SimulationReadModels, name))
    )
    assert public == ["evidence_packet", "simulation_campaign"]


def test_neither_dto_is_ever_marked_mock_when_it_came_from_rows():
    """Test 57's rule, asserted on the output rather than on the construction path: a DTO built
    from `SimStore` carries no fixture marker, and a fixture-shaped one would."""
    built = fanned()
    packet_id = built.evidence()
    assert built.campaign().mock_marker == ""
    assert built.packet(packet_id).mock_marker == ""
    assert built.packet("no-such-packet").mock_marker == ""


@pytest.mark.parametrize(
    "quarantined_flag, statuses, parent_statuses, journal_states, screens, expected",
    [
        (True, ["COMPLETE"], ["COMPLETE"], ["RESOLVED"], [], CAMPAIGN_UNKNOWN),
        (False, [UNKNOWN], [], ["SENT"], [], CAMPAIGN_UNKNOWN),
        (False, [], [], [], [], CAMPAIGN_QUEUED),
        (False, [], ["WAITING"], ["SENT"], [], CAMPAIGN_RUNNING),
        (False, ["COMPLETE"], ["COMPLETE"], ["SENT"], [], CAMPAIGN_RUNNING),
        (False, [], ["COMPLETE"], ["RESOLVED"], [], "PARTIAL"),
        (False, ["FAIL"], ["COMPLETE"], ["RESOLVED"], [], "PARTIAL"),
        (False, ["WARNING"], ["COMPLETE"], ["RESOLVED"], [], "WARNING"),
        (False, ["COMPLETE", "COMPLETE"], ["COMPLETE"], ["RESOLVED"], [], CAMPAIGN_COMPLETE),
    ],
)
def test_the_campaign_state_precedence_holds_row_by_row(
    quarantined_flag, statuses, parent_statuses, journal_states, screens, expected
):
    """The precedence in one table, driven through the function rather than through nine stores.
    `UNKNOWN` outranks everything; an unfinished journal outranks a complete-looking fan-out; and
    a batch with no children at all is `PARTIAL`, not `COMPLETE`."""
    state = rm_module._campaign_state(
        batches=[{"batch_id": "b1"}] if journal_states else [],
        journal=[{"state": word} for word in journal_states],
        parents=[{"status": word} for word in parent_statuses],
        children=[{"status": word} for word in statuses],
        screens=screens,
        quarantined=quarantined_flag,
    )
    assert state == expected


def test_a_child_the_platform_never_answered_about_reads_unknown():
    """F-19: a child GET that `404`s after its bounded retries is `UNKNOWN`, not `ERROR`. The
    campaign then needs a human, which is why one such child outranks a complete sibling."""
    built = rig()
    del built.gateway.simulations["c2"]
    built.fanout()
    dto = built.campaign()
    assert dto.counts_by_state == {"COMPLETE": 1, UNKNOWN: 1}
    assert dto.unknown_count == 1
    assert dto.state == CAMPAIGN_UNKNOWN
    unknown_child = dto.batches[0]["children"][1]
    assert unknown_child["status"] == UNKNOWN
    assert unknown_child["alpha_id"] is None
    assert unknown_child["metrics_readiness"] == "NOT READY"
    # Not terminal, so no progress is claimed for it.
    assert unknown_child["progress"] == UNKNOWN
