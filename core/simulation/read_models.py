"""B7's two read models, populated from `SimStore` rather than from fixtures (test 57).

`SimulationCampaignDTO` and `EvidencePacketDTO` are the *only* two read-model adapters B7
builds — §16 puts every other one in B8 — and they exist so the UI can render real work
before B8 arrives. Nothing here writes: every method is a projection of rows that some other
unit already committed.

Three decisions shape the whole module.

**A campaign is a hypothesis version.** `campaign_id` is a `hypothesis_version_id`, because
that is the only identity the journal, the batch table and B5's budget all agree on. A
`batch_id` changes when the packer shrinks (§8.4), and a `parent_id` does not exist until a
POST lands, so neither can name a campaign that has been packed but not submitted.

**A field the store has no row for reads `"UNKNOWN"`, never `0` and never `None`.** A zero
progress and an unmeasured progress render identically once they reach a progress bar, and
B7's whole posture is that the two are different facts (§2's `[UNMEASURED]` discipline).

**No URL is built or parsed here.** `progress_url` is passed through exactly as the platform
gave it (S-4), and `raw_response_reference` names the row that holds the evidence rather than
an endpoint (§19 rule 6) — a read model is the last place a URL should be assembled from
parts.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Mapping, Optional, Sequence

from ..contracts.dtos import (
    CORRELATION_BASIS_PREFIX, EvidencePacketDTO, Provenance, QuotaCost, RecordSetAvailability,
    RecordSetRef, SimulationCampaignDTO, SimulationPath, all_record_sets,
)
# `core.evidence` already imports `core.simulation`; this is the one import back the other way,
# and it takes three constants and a predicate rather than a class. The alternative was a local
# copy of the two fact keys, which is how a writer and a reader of the same blob come to
# disagree about what the blob is called.
from ..evidence.correlation_basis import BASIS_FACT_KEY, SERIES_FACT_KEY, is_daily_basis
from ..worldquant.capability_profile import MULTISIM_SHARED_SETTINGS
from . import status_map
from .contracts import is_terminal_journal_state
from .sim_store import SimStore

#: The word a read model uses for "the store has no row for this". Never `0`, never `None`.
UNKNOWN = "UNKNOWN"

#: The recorder of a journal transition, not a claim about who the platform thinks acted.
#: Every `sim_journal_transition` row was written by this package; a human resolution names
#: its own `human_id` on the quarantine row, and :func:`_timeline` prefers that when present.
MACHINE_ACTOR = "b7-simulation-engine"

#: Campaign states, in the precedence :func:`_campaign_state` applies them. `UNKNOWN` outranks
#: everything because a campaign with one unresolved attempt needs a human before it needs a
#: summary, and a campaign that reads `COMPLETE` while a quarantine is open is the exact
#: misreport §20 exists to prevent.
CAMPAIGN_UNKNOWN = "UNKNOWN"
CAMPAIGN_RUNNING = "RUNNING"
CAMPAIGN_PARTIAL = "PARTIAL"
CAMPAIGN_WARNING = "WARNING"
CAMPAIGN_COMPLETE = "COMPLETE"
CAMPAIGN_QUEUED = "QUEUED"

#: A packed child the platform was never asked about. Counted in `counts_by_state` under its
#: own word rather than folded into a platform status, because "we never sent it" and "the
#: platform has not answered yet" are different states with different next actions.
NOT_SUBMITTED = "NOT_SUBMITTED"

#: A local screening run, in `counts_by_state`. It is a look at the data and a statistical
#: trial (U-7), so it is counted -- but it is not a platform child, so it is not a child.
LOCAL_SCREEN = "LOCAL_SCREEN"

#: What `evidence_packet` puts in `sources` when the packet's record-set rows name none. A
#: packet always has at least the child response behind it, so an empty list would understate.
CHILD_SOURCE = "simulation child response"


def _loads(payload: Any, *, default: Any = None) -> Any:
    """Stored JSON back to Python, with a malformed blob reading as absent.

    `json.loads` and nothing else: S-6 forbids `eval`, and a stored row is not trusted input
    just because this process wrote it. A blob that will not parse returns ``default`` rather
    than raising, because one unreadable `location_json` must not take a whole campaign
    screen down -- the field it feeds already has an "unknown" rendering.
    """
    if payload is None or payload == "":
        return default
    if isinstance(payload, (Mapping, list, tuple)):
        return payload
    try:
        return json.loads(str(payload))
    except (TypeError, ValueError):
        return default


def _present(value: Any) -> Any:
    """``value``, or :data:`UNKNOWN` when the store has nothing. `0` and `False` survive."""
    return UNKNOWN if value is None or value == "" else value


def _field(record: Any, name: str, default: Any = "") -> Any:
    """One field off a record that may be a dataclass, a mapping, or `None`.

    B5's provenance lookup is typed as returning a `Mapping`, `PreregistrationStore` returns a
    frozen dataclass, and a caller may wire either. Reading both shapes here is cheaper than an
    adapter layer and keeps the "absent" case a value rather than an `AttributeError`.
    """
    if record is None:
        return default
    if isinstance(record, Mapping):
        return record.get(name, default)
    return getattr(record, name, default)


def _quota_word(value: Any) -> QuotaCost:
    """A stored `quota_cost` as the DTO's enum.

    The column holds digits or the literal `UNKNOWN`. Digits mean the platform counted this
    child, which is `COUNTED`; there is no path that stores a real zero, and `NONE` is
    therefore unreachable from a row -- exactly as §5's local rule requires, since `NONE` on a
    BrainLabs packet is a refusal in both DTOs' `__post_init__`.
    """
    text = str(value or "").strip()
    return QuotaCost.COUNTED if text.isdigit() and int(text) > 0 else QuotaCost.UNKNOWN


def _path_word(value: Any) -> SimulationPath:
    try:
        return SimulationPath(str(value))
    except ValueError:
        return SimulationPath.UNKNOWN


def _campaign_path(children: Sequence[Mapping[str, Any]],
                   screens: Sequence[Mapping[str, Any]]) -> SimulationPath:
    """One `simulation_path` for a campaign whose rows may carry several.

    A campaign that touched the platform reads `REMOTE_API` even when it also screened
    locally, because the consequence the field drives -- quota was spent, promotion is
    possible -- is true as soon as one remote child exists. Collapsing that to `UNKNOWN` for
    tidiness would make a campaign with real alphas in it look unpromotable.
    """
    paths = {_path_word(row.get("simulation_path")) for row in children}
    paths.update(_path_word(row.get("simulation_path")) for row in screens)
    if SimulationPath.REMOTE_API in paths:
        return SimulationPath.REMOTE_API
    if paths == {SimulationPath.BRAINLABS_LOCAL}:
        return SimulationPath.BRAINLABS_LOCAL
    return SimulationPath.UNKNOWN


def _campaign_state(
    *,
    batches: Sequence[Mapping[str, Any]],
    journal: Sequence[Mapping[str, Any]],
    parents: Sequence[Mapping[str, Any]],
    children: Sequence[Mapping[str, Any]],
    screens: Sequence[Mapping[str, Any]],
    quarantined: bool,
) -> str:
    """One word for a campaign, by the precedence the constants above document.

    `WARNING` sits *below* `PARTIAL` rather than above it: a batch with one warning and one
    error is more usefully described by the error, and §4's rule that `WARNING` is not a clean
    pass is carried by the child rows and by `counts_by_state`, which keep the two apart.
    """
    statuses = [str(row.get("status") or "") for row in children]
    parent_statuses = [str(row.get("status") or "") for row in parents]
    unknown = any(status_map.is_child_unknown(status) for status in statuses + parent_statuses)
    if quarantined or unknown:
        return CAMPAIGN_UNKNOWN
    if not batches and not screens:
        return CAMPAIGN_QUEUED
    in_flight = any(not _terminal(status) for status in parent_statuses)
    unfinished = any(
        not is_terminal_journal_state(str(row.get("state") or "INTENT")) for row in journal
    )
    if in_flight or unfinished:
        return CAMPAIGN_RUNNING
    if not statuses:
        return CAMPAIGN_COMPLETE if screens else CAMPAIGN_PARTIAL
    if any(_failed(status) for status in statuses):
        return CAMPAIGN_PARTIAL
    if any(_warned(status) for status in statuses):
        return CAMPAIGN_WARNING
    return CAMPAIGN_COMPLETE


# Three guarded predicates. `status_map`'s own raise on an unrecognised status when asked
# about one, which is right for a decision path and wrong here: a read model that raises while
# rendering a row it did not write takes a whole screen down over one odd word. An
# unrecognised status is therefore treated as *not* terminal, *not* failed and *not* warned --
# the readings that keep a campaign looking unfinished rather than quietly finished.
def _terminal(status: Any) -> bool:
    return status_map.is_known(status) and status_map.is_terminal(status)


def _failed(status: Any) -> bool:
    return status_map.is_known(status) and status_map.is_failure(status)


def _warned(status: Any) -> bool:
    return status_map.is_known(status) and status_map.is_warning(status)


class SimulationReadModels:
    """`SimStore` rows as the two DTOs the UI already knows how to render.

    Read-only by construction: the store is used through its `SELECT`-only reader methods and
    nothing on this class writes. That is the property that makes it safe to call from a UI
    thread while a job is mid-flight -- a projection cannot corrupt what it is projecting.

    ``provenance`` is B5's lookup (`ResearchPipeline.simulation_provenance`), keyed by
    `family_id`. It is optional because the campaign DTO is useful without it and refusing to
    render a campaign for want of a preregistration record would hide the very work an
    operator is trying to inspect. When it is absent the campaign's `rule_bundle_hash` reads
    `UNKNOWN` rather than a guess. The *packet* never needs it: a stored packet carries its own
    `rule_bundle_hash` and `prereg_id`, because §9 refuses to build one without them.
    """

    def __init__(
        self,
        store: SimStore,
        *,
        provenance: Optional[Callable[[str], Any]] = None,
    ) -> None:
        self.store = store
        self.provenance = provenance

    # -- campaign ------------------------------------------------------------

    def simulation_campaign(self, campaign_id: str = "campaign-fixture") -> SimulationCampaignDTO:
        """The campaign for one `hypothesis_version_id`.

        An id with no rows behind it returns an empty `QUEUED` campaign rather than raising.
        The UI asks for a campaign before one exists -- that is what a queued hypothesis *is*
        -- and a `KeyError` at that moment is indistinguishable, on screen, from a backend
        fault. `mock_marker` is `""` either way: an empty real campaign is still real.
        """
        hypothesis_version_id = str(campaign_id)
        journal = self.store.journal_rows_for_hypothesis(hypothesis_version_id)
        batch_rows = self.store.batches_for_hypothesis(hypothesis_version_id)
        screens = self.store.local_screens_for_hypothesis(hypothesis_version_id)
        attempts = {
            (str(row.get("idempotency_key")), int(row.get("attempt_ordinal") or 0)): row
            for row in journal
        }
        batches: list[dict[str, Any]] = []
        parents: list[Mapping[str, Any]] = []
        children: list[Mapping[str, Any]] = []
        for row in batch_rows:
            view, batch_parents, batch_children = self._batch_view(row, attempts)
            batches.append(view)
            parents.extend(batch_parents)
            children.extend(batch_children)
        return self._campaign_dto(
            hypothesis_version_id=hypothesis_version_id, journal=journal, batch_rows=batch_rows,
            batches=batches, parents=parents, children=children, screens=screens,
        )

    def _campaign_dto(
        self,
        *,
        hypothesis_version_id: str,
        journal: Sequence[Mapping[str, Any]],
        batch_rows: Sequence[Mapping[str, Any]],
        batches: Sequence[dict[str, Any]],
        parents: Sequence[Mapping[str, Any]],
        children: Sequence[Mapping[str, Any]],
        screens: Sequence[Mapping[str, Any]],
    ) -> SimulationCampaignDTO:
        """The counting half of :meth:`simulation_campaign`, kept separate so it is testable
        against hand-built row lists as well as against a live store."""
        quarantines = self._open_quarantines(journal)
        counts = self._counts_by_state(batches=batches, children=children, screens=screens)
        family_id = next((str(row["family_id"]) for row in journal if row.get("family_id")), "")
        path = _campaign_path(children, screens)
        state = _campaign_state(
            batches=batch_rows, journal=journal, parents=parents, children=children,
            screens=screens, quarantined=bool(quarantines),
        )
        return SimulationCampaignDTO(
            campaign_id=hypothesis_version_id,
            hypothesis_id=hypothesis_version_id,
            state=state,
            batches=list(batches),
            parent_count=len(parents),
            child_count=len(children),
            counts_by_state=counts,
            quota_reserved=self._quota_reserved(batch_rows, journal),
            quota_accepted=sum(
                1 for row in children if _quota_word(row.get("quota_cost")) is QuotaCost.COUNTED
            ),
            unknown_count=sum(
                1 for row in children if status_map.is_child_unknown(row.get("status"))
            ) + len(quarantines),
            last_event=self._last_event(journal, screens),
            simulation_path=path,
            # `COUNTED` needs a child the platform charged for. A campaign that has only been
            # packed has spent nothing, and saying `COUNTED` there would put quota on the
            # screen for work that never left the process.
            quota_cost=(
                QuotaCost.COUNTED
                if any(_quota_word(row.get("quota_cost")) is QuotaCost.COUNTED for row in children)
                else QuotaCost.UNKNOWN
            ),
            provenance_block=self._campaign_provenance(
                hypothesis_version_id=hypothesis_version_id, family_id=family_id,
                journal=journal, batch_rows=batch_rows, status=state,
            ),
            # The field's default is `True`, which is the right default for a *contract* and
            # the wrong answer for a campaign: eligibility is a property of the rows, so it is
            # read off them. No child, or no promotable child, is not eligible -- and a local
            # campaign is forced to `False` by `__post_init__` regardless of what is passed.
            promotion_eligible=any(bool(row.get("promotion_eligible")) for row in children),
            mock_marker="",
        )

    def _open_quarantines(
        self, journal: Sequence[Mapping[str, Any]]
    ) -> tuple[Mapping[str, Any], ...]:
        """The still-open `UNKNOWN_EXTERNAL_STATE` rows for this campaign's attempts.

        Looked up per attempt rather than by a campaign-wide scan because `sim_unknown_state`
        is keyed by `idempotency_key` and has no hypothesis column -- and adding one would put
        the same fact in two tables, which is how the two come to disagree.
        """
        found = []
        for row in journal:
            key = str(row.get("idempotency_key") or "")
            if not key:
                continue
            quarantine = self.store.quarantine(key)
            if quarantine is not None and str(quarantine.get("state")) == "OPEN":
                found.append(quarantine)
        return tuple(found)

    @staticmethod
    def _counts_by_state(
        *,
        batches: Sequence[Mapping[str, Any]],
        children: Sequence[Mapping[str, Any]],
        screens: Sequence[Mapping[str, Any]],
    ) -> dict[str, int]:
        """Every row this campaign produced, by the word that describes it.

        Three vocabularies share one mapping on purpose: the platform's eight statuses plus
        B7's `UNKNOWN` for children the platform answered about, :data:`NOT_SUBMITTED` for
        children that were packed and never sent, and :data:`LOCAL_SCREEN` for runs that never
        involved the platform. Folding the last two into a platform status would make a
        campaign look like it had asked for something it never asked for.
        """
        counts: dict[str, int] = {}
        for row in children:
            word = str(row.get("status") or UNKNOWN)
            counts[word] = counts.get(word, 0) + 1
        pending = sum(
            1
            for batch in batches
            for child in batch.get("children", ())
            if str(child.get("status")) == NOT_SUBMITTED
        )
        if pending:
            counts[NOT_SUBMITTED] = pending
        if screens:
            counts[LOCAL_SCREEN] = len(screens)
        return counts

    @staticmethod
    def _quota_reserved(
        batch_rows: Sequence[Mapping[str, Any]], journal: Sequence[Mapping[str, Any]]
    ) -> int:
        """Children this campaign asked the platform to run, whatever came back.

        A batch counts once its attempt has left `INTENT` for anything except `REJECTED`: a
        `SENT` attempt spent quota, a `RESOLVED` one spent it, and an `UNKNOWN` one *may* have
        spent it and must be reported as though it did (§20.1). A `REJECTED` attempt never
        reached the platform, and an `INTENT` one has not been offered yet.
        """
        spent_states = {"SENT", "UNKNOWN", "RESOLVED"}
        states = {
            (str(row.get("idempotency_key")), int(row.get("attempt_ordinal") or 0)):
                str(row.get("state") or "INTENT")
            for row in journal
        }
        total = 0
        for batch in batch_rows:
            key = str(batch.get("idempotency_key"))
            ordinal = int(batch.get("attempt_ordinal") or 0)
            if states.get((key, ordinal)) in spent_states:
                total += int(batch.get("size") or 0)
        return total

    def _last_event(
        self, journal: Sequence[Mapping[str, Any]], screens: Sequence[Mapping[str, Any]]
    ) -> str:
        """The newest thing that happened, as `"<state> — <reason_code>"`.

        A reason code and a state, never platform prose: this string lands on a screen, and
        §19 rule 11 keeps platform text and tracebacks out of one. The prose the platform did
        send is on the child row, wrapped, where a human asks for it deliberately.
        """
        newest: tuple[str, str, str] | None = None
        for row in journal:
            for event in self.store.transitions(str(row.get("idempotency_key") or "")):
                stamp = str(event.get("occurred_at") or "")
                if newest is None or stamp >= newest[0]:
                    newest = (stamp, str(event.get("to_state") or ""),
                              str(event.get("reason_code") or ""))
        for screen in screens:
            stamp = str(screen.get("ran_at") or "")
            if newest is None or stamp > newest[0]:
                newest = (stamp, LOCAL_SCREEN,
                          str(screen.get("reason_code") or "SCREEN_RECORDED"))
        if newest is None:
            return ""
        return f"{newest[1]} — {newest[2]}" if newest[2] else newest[1]

    def _family_record(self, family_id: str) -> Any:
        """B5's preregistration record for a family, or `None`.

        Every failure mode collapses to `None`: no lookup wired, an unknown family, or a
        lookup that raises. A read model that propagated the raise would make a campaign
        unviewable because of a governance record it does not need in order to be true.
        """
        if not family_id or self.provenance is None:
            return None
        try:
            return self.provenance(family_id)
        except Exception:  # noqa: BLE001 - a projection never fails over a lookup
            return None

    def _campaign_provenance(
        self,
        *,
        hypothesis_version_id: str,
        family_id: str,
        journal: Sequence[Mapping[str, Any]],
        batch_rows: Sequence[Mapping[str, Any]],
        status: str,
    ) -> Provenance:
        """The campaign's provenance block, from rows rather than from defaults.

        `config_hash` is the newest `batch_hash`, not a config's own hash: a campaign's
        configuration *is* the batch it submitted, and the batch hash is the value the journal
        already attests to. `version` is the highest `attempt_ordinal`, so a campaign re-armed
        after a rejection reads as version 2 rather than as a second version-1 campaign.
        """
        record = self._family_record(family_id)
        rule_bundle = str(_field(record, "rule_bundle_hash", "") or "")
        created = ""
        if journal:
            created = str(journal[0].get("created_at") or "")
        elif batch_rows:
            created = str(batch_rows[0].get("created_at") or "")
        block: dict[str, Any] = {
            "entity_id": hypothesis_version_id or UNKNOWN,
            "parent_id": family_id or None,
            "version": max((int(row.get("attempt_ordinal") or 1) for row in journal), default=1),
            "config_hash": str(batch_rows[-1].get("batch_hash")) if batch_rows else UNKNOWN,
            "rule_bundle_hash": rule_bundle or UNKNOWN,
            "status": status,
        }
        if created:
            block["created_at"] = created
        return Provenance(**block)

    # -- batches and children ------------------------------------------------

    def _batch_view(
        self, batch: Mapping[str, Any], attempts: Mapping[tuple[str, int], Mapping[str, Any]]
    ) -> tuple[dict[str, Any], tuple[Mapping[str, Any], ...], tuple[Mapping[str, Any], ...]]:
        """One batch in the shape the UI's `batches[]` already uses, plus its raw rows.

        The raw parents and children come back alongside the view so the campaign can count
        them without re-reading the store or digging back through the dicts it just built.

        The batch's `state` is the parent's platform status when a parent exists, and the
        journal's state when one does not. Those are two different vocabularies in one field,
        which the UI already expects -- its own fixture puts `UNKNOWN_EXTERNAL_STATE` and
        `COMPLETE` in the same key -- and collapsing them would lose the distinction between
        "the platform said" and "we never got that far".
        """
        batch_id = str(batch.get("batch_id") or "")
        key = str(batch.get("idempotency_key"))
        ordinal = int(batch.get("attempt_ordinal") or 0)
        attempt = attempts.get((key, ordinal))
        parents = self.store.parents_for_batch(batch_id)
        parent = parents[-1] if parents else None
        resolved: list[Mapping[str, Any]] = []
        for row in parents:
            resolved.extend(self.store.children_for(str(row.get("parent_id") or "")))
        intents = {
            int(row.get("child_index") or 0): row for row in self.store.batch_children(batch_id)
        }
        children = [self._child_view(row, intents) for row in resolved]
        claimed = {int(row.get("child_index") or 0) for row in resolved}
        children.extend(
            self._intent_view(row, parent_id=str(_field(parent, "parent_id", "") or ""))
            for index, row in sorted(intents.items()) if index not in claimed
        )
        children.sort(key=lambda item: item.get("child_index", 0))
        view = {
            "batch_id": batch_id,
            "experiment_round": _present(batch.get("ladder_index")),
            "parent_id": _present(_field(parent, "parent_id", "")),
            # Verbatim, never rebuilt from parts (S-4). The platform gave us this string and
            # this string is the only one that identifies the simulation it opened.
            "progress_url": _present(
                _field(parent, "progress_url", "") or (attempt or {}).get("progress_url")
            ),
            "state": self._batch_state(parent, attempt),
            "shared_settings": self._shared_settings(batch),
            "submitted_at": _present(_field(parent, "created_at", "")),
            "retry_after": _present(_field(parent, "last_retry_after", None)),
            "reservation_id": _present((attempt or {}).get("reservation_id")),
            "progress": _present(_field(parent, "progress", None)),
            "expected_child_count": int(
                _field(parent, "child_count", None) or batch.get("size") or 0
            ),
            "children": children,
            "children_discovered_at": self._discovered_at(resolved),
            "children_fetch_state": str(_field(parent, "fanout_state", "NONE") or "NONE"),
            "timeline": self._timeline(key, ordinal),
            "batch_hash": str(batch.get("batch_hash") or ""),
            "attempt_ordinal": ordinal,
            "size": int(batch.get("size") or 0),
            "path": str(batch.get("path") or UNKNOWN),
        }
        return view, tuple(parents), tuple(resolved)

    @staticmethod
    def _batch_state(parent: Any, attempt: Any) -> str:
        """The parent's platform status, else the journal's state, else `INTENT`."""
        status = str(_field(parent, "status", "") or "")
        if status:
            return status
        return str((attempt or {}).get("state") or "INTENT")

    @staticmethod
    def _shared_settings(batch: Mapping[str, Any]) -> dict[str, Any]:
        """The five settings a parent shares, labelled by B1's own tuple (§5.1).

        Zipped against `MULTISIM_SHARED_SETTINGS` rather than against five literals here: the
        stored `group_key_json` is positional, and a hand-written key list in this module would
        be a second definition of the order that the packer and the platform already agree on.
        """
        values = _loads(batch.get("group_key_json"), default=[]) or []
        if isinstance(values, Mapping):
            return {str(key): value for key, value in values.items()}
        return {
            name: values[index] if index < len(values) else UNKNOWN
            for index, name in enumerate(MULTISIM_SHARED_SETTINGS)
        }

    @staticmethod
    def _discovered_at(children: Sequence[Mapping[str, Any]]) -> Any:
        """When this batch's children first became visible, or `None`.

        The earliest `resolved_at`, because fan-out writes every child row in one transaction
        (§8.2) -- so the earliest is the moment the list was read, and a later one belongs to a
        subsequent re-read. `None` rather than `UNKNOWN` when there are no children: the UI's
        own fixture uses `None` in this key for a batch whose children were never discovered.
        """
        stamps = [str(row.get("resolved_at")) for row in children if row.get("resolved_at")]
        return min(stamps) if stamps else None

    def _timeline(self, idempotency_key: str, attempt_ordinal: int) -> list[dict[str, Any]]:
        """This attempt's journal transitions, oldest first.

        `reason` is a reason code, and `actor` is whoever *recorded* the row -- which is always
        this package, because `sim_journal_transition` has no `human_id` column: a human action
        names itself on the quarantine row (§20.3) and this table only ever holds machine
        writes. Nothing here is platform prose (§19 rule 11), and the `platform_status` column
        travels as its own key so a reader can see what the platform said without it being
        narrated at them.
        """
        events = []
        for row in self.store.transitions(idempotency_key):
            if int(row.get("attempt_ordinal") or 0) != int(attempt_ordinal):
                continue
            events.append({
                "state": str(row.get("to_state") or ""),
                "from_state": str(row.get("from_state") or ""),
                "actor": MACHINE_ACTOR,
                "timestamp": str(row.get("occurred_at") or ""),
                "reason": str(row.get("reason_code") or ""),
                "classification": _present(row.get("classification")),
                "http_status": _present(row.get("http_status")),
                "platform_status": _present(row.get("platform_status")),
            })
        return events

    def _child_view(
        self, child: Mapping[str, Any], intents: Mapping[int, Mapping[str, Any]]
    ) -> dict[str, Any]:
        """One resolved child, joined to the config it was packed from.

        `evidence_packet` is the packet id when one exists and the words `"NOT AVAILABLE"` when
        none does -- not an empty string, which renders as a missing element rather than as an
        absent packet. `metrics_readiness` follows `is_success` rather than `is_clean`, because
        a `WARNING` child does have metrics; whether they should be trusted is the gate's
        question and the warning travels beside them for it (N-22, N-23).
        """
        index = int(child.get("child_index") or 0)
        intent = intents.get(index, {})
        config = _loads(intent.get("config_json"), default={}) or {}
        status = str(child.get("status") or UNKNOWN)
        packet = self.store.packet_for(str(child.get("child_id") or ""))
        return {
            "child_id": str(child.get("child_id") or ""),
            "parent_id": str(child.get("parent_simulation_id") or ""),
            "child_index": index,
            "correlation_id": str(child.get("correlation_id") or ""),
            "alpha_id": child.get("alpha_id"),
            "status": status,
            "progress": 1.0 if _terminal(status) else _present(None),
            "simulation_path": str(child.get("simulation_path") or UNKNOWN),
            "quota_cost": _present(child.get("quota_cost")),
            "promotion_eligible": bool(child.get("promotion_eligible")),
            "config_hash": str(intent.get("config_hash") or UNKNOWN),
            "expression": config.get("expression", UNKNOWN),
            "universe": config.get("universe", UNKNOWN),
            "decay": config.get("decay", UNKNOWN),
            "neutralization": config.get("neutralization", UNKNOWN),
            "truncation": config.get("truncation", UNKNOWN),
            "error_message": child.get("message_wrapped"),
            "error_location": _loads(child.get("location_json")),
            "metrics_readiness": "READY" if status_map.is_known(status)
            and status_map.is_success(status) else "NOT READY",
            "resolved_at": _present(child.get("resolved_at")),
            "ledger_row_key": _present(child.get("ledger_row_key")),
            "evidence_packet": str(packet["packet_id"]) if packet else "NOT AVAILABLE",
        }

    @staticmethod
    def _intent_view(intent: Mapping[str, Any], *, parent_id: str) -> dict[str, Any]:
        """A packed child the platform has not answered about, in the same shape as a resolved
        one so the UI needs no second branch. Its status is :data:`NOT_SUBMITTED` and every
        platform-supplied field is absent rather than defaulted -- there is no alpha, no quota
        cost and no path yet, and a zero in any of them would be a fact we do not have."""
        config = _loads(intent.get("config_json"), default={}) or {}
        return {
            "child_id": UNKNOWN,
            "parent_id": parent_id or UNKNOWN,
            "child_index": int(intent.get("child_index") or 0),
            "correlation_id": str(intent.get("correlation_id") or ""),
            "alpha_id": None,
            "status": NOT_SUBMITTED,
            "progress": _present(None),
            "simulation_path": SimulationPath.UNKNOWN.value,
            "quota_cost": UNKNOWN,
            "promotion_eligible": False,
            "config_hash": str(intent.get("config_hash") or UNKNOWN),
            "expression": config.get("expression", UNKNOWN),
            "universe": config.get("universe", UNKNOWN),
            "decay": config.get("decay", UNKNOWN),
            "neutralization": config.get("neutralization", UNKNOWN),
            "truncation": config.get("truncation", UNKNOWN),
            "error_message": None,
            "error_location": None,
            "metrics_readiness": "NOT READY",
            "resolved_at": UNKNOWN,
            "ledger_row_key": UNKNOWN,
            "evidence_packet": "NOT AVAILABLE",
        }

    # -- evidence packet -----------------------------------------------------

    def evidence_packet(self, packet_id: str = "packet-child-01") -> EvidencePacketDTO:
        """A stored packet as the DTO, or an honest empty one when there is no such packet.

        The absent case is not an exception for the same reason the campaign's is not: a UI that
        asks for a packet before the `FETCH_RECORD_SETS` job has run is asking a reasonable
        question, and the answer is "no packet yet", which the DTO can say. It says it with
        `missing_evidence=["PACKET_NOT_FOUND"]` and all nineteen record sets `NOT_FETCHED` --
        never with a hash-shaped empty string that a council could cite.
        """
        row = self.store.packet(str(packet_id))
        if row is None:
            return EvidencePacketDTO(
                packet_id=str(packet_id),
                missing_evidence=["PACKET_NOT_FOUND"],
                record_sets=all_record_sets(),
                provenance_block=Provenance(entity_id=str(packet_id), status="NOT_FOUND"),
                mock_marker="",
            )
        return self._packet_dto(row)

    def _packet_dto(self, row: Mapping[str, Any]) -> EvidencePacketDTO:
        packet_id = str(row.get("packet_id") or "")
        child_id = str(row.get("child_id") or "")
        facts = _loads(row.get("facts_json"), default={}) or {}
        derived = _loads(row.get("derived_json"), default={}) or {}
        stored_provenance = _loads(row.get("provenance_json"), default={}) or {}
        refs = self._record_set_refs(packet_id)
        series = facts.get(SERIES_FACT_KEY) if isinstance(facts, Mapping) else None
        basis, basis_recorded = self._basis(facts, series)
        unverified = list(self._unverified(facts))
        if not basis_recorded:
            unverified.append("correlation basis not recorded in the packet")
        return EvidencePacketDTO(
            packet_id=packet_id,
            packet_hash=str(row.get("packet_hash") or ""),
            sources=self._sources(refs, prereg_id=str(row.get("prereg_id") or "")),
            observed_facts=self._observed_facts(facts),
            derived_metrics=self._derived_metrics(derived, packet_id=packet_id),
            # B7 runs no model and asserts no interpretation: §16 puts every council seat in
            # B8. An empty list here is the read model refusing to invent an author.
            model_interpretations=[],
            model_identities=[],
            unverified_items=unverified,
            missing_evidence=list(self.store.missing_for(packet_id)),
            configuration_hash=str(row.get("config_hash") or ""),
            rule_bundle_hash=str(row.get("rule_bundle_hash") or ""),
            parent_entities=self._parent_entities(row),
            simulation_ids=[str(row.get("parent_id") or ""), child_id],
            # A row name, not an endpoint (§19 rule 6). The evidence is in the store; a URL
            # here would be a second, unversioned way to find it.
            raw_response_reference=f"sim_child:{child_id}" if child_id else "",
            daily_pnl=self._daily_pnl(series),
            data_window=self._data_window(row, derived),
            review_timestamps={"packet_built": str(row.get("created_at") or "")},
            provenance=[dict(stored_provenance)] if stored_provenance else [],
            # DSR, PBO and every other statistic are B8's; a packet carries the inputs.
            statistical_diagnostics=[],
            record_sets=refs,
            correlation_basis=basis,
            simulation_path=_path_word(row.get("simulation_path")),
            quota_cost=_quota_word(row.get("quota_cost")),
            promotion_eligible=bool(row.get("promotion_eligible")),
            record_set_availability=dict(self.store.availability_for(packet_id)),
            created_at=str(row.get("created_at") or ""),
            provenance_block=self._packet_provenance(row, stored_provenance),
            mock_marker="",
        )

    def _record_set_refs(self, packet_id: str) -> tuple[RecordSetRef, ...]:
        """The packet's per-set availability rows as `RecordSetRef`s.

        Returned as they are stored, with no padding to nineteen: `EvidencePacketDTO`'s
        `__post_init__` is the one place that guarantees all nineteen stay enumerable, and
        padding here as well would mean two implementations of the same invariant.
        """
        refs = []
        for row in self.store.record_sets_for(packet_id):
            name = str(row.get("set_name") or "")
            try:
                availability = RecordSetAvailability(str(row.get("availability") or ""))
            except ValueError:
                availability = RecordSetAvailability.UNKNOWN
            refs.append(RecordSetRef(
                name=name,
                title=str(row.get("title") or "") or name.replace("-", " ").title(),
                availability=availability,
                source=str(row.get("source") or UNKNOWN),
                fetched_at=row.get("fetched_at"),
            ))
        return tuple(refs)

    @staticmethod
    def _sources(refs: Sequence[RecordSetRef], *, prereg_id: str) -> list[str]:
        """What this packet was built on: the child response, the fetchers, the prereg."""
        sources = [CHILD_SOURCE]
        sources.extend(sorted({ref.source for ref in refs if ref.source and ref.source != UNKNOWN}))
        if prereg_id:
            sources.append(f"preregistration:{prereg_id}")
        return sources

    @staticmethod
    def _basis(facts: Any, series: Any) -> tuple[str, bool]:
        """The packet's correlation basis and whether the packet actually recorded one.

        Read from the packet, never defaulted into existence. `_refuse_wrong_basis` already
        makes a non-daily packet unbuildable, so an unrecorded basis means the packet was built
        without a series at all -- and the DTO's field, which must start with `daily-pnl`, then
        describes the *only* basis B7 will ever compute rather than one this packet carries.
        The boolean is what puts that distinction in `unverified_items`.
        """
        recorded = ""
        if isinstance(series, Mapping):
            recorded = str(series.get("basis") or "")
        if not recorded and isinstance(facts, Mapping):
            recorded = str(facts.get(BASIS_FACT_KEY) or "")
        if recorded and is_daily_basis(recorded):
            return recorded, True
        return CORRELATION_BASIS_PREFIX, False

    @staticmethod
    def _unverified(facts: Any) -> tuple[str, ...]:
        """What this packet carries without being able to vouch for its meaning.

        Exactly one entry, and it is a documented gap rather than a hedge: `yearly-stats` is
        the set `B7.md:309` says supplies the IS-ladder inputs directly, and it is the one set
        whose columns `2.md:5055` does not list. The rows go in verbatim under the platform's
        own property names (that is `_facts`' rule), so a reader has to be told that the names
        are the platform's and their meaning is not documented anywhere B7 can cite.
        """
        if isinstance(facts, Mapping) and facts.get("yearly_stats"):
            return (
                "yearly-stats property names are the platform's own; their meaning is not"
                " documented (2.md:5055 lists the other sets)",
            )
        return ()

    @staticmethod
    def _observed_facts(facts: Any) -> list[dict[str, Any]]:
        """`facts` as labelled rows. The series is excluded: it has its own field.

        `source` is `"platform"` for every row, because that is what `facts` *means* in a
        packet -- what the platform said, transcribed (§9.4). Anything we concluded is in
        `derived` and comes back through :meth:`_derived_metrics` with a different label.
        """
        if not isinstance(facts, Mapping):
            return []
        return [
            {"label": str(key), "value": value, "source": "platform"}
            for key, value in sorted(facts.items())
            if key not in {SERIES_FACT_KEY, BASIS_FACT_KEY}
        ]

    @staticmethod
    def _derived_metrics(derived: Any, *, packet_id: str) -> list[dict[str, Any]]:
        """`derived` as labelled rows, each pointing back at the packet it was derived from."""
        if not isinstance(derived, Mapping):
            return []
        return [
            {"name": str(key), "value": value, "kind": "derived", "evidence_id": packet_id}
            for key, value in sorted(derived.items())
        ]

    @staticmethod
    def _daily_pnl(series: Any) -> list[dict[str, Any]]:
        """The stored series as `[{"date": ..., "value": ...}]`, or an empty list.

        Zipped, so a series whose dates and values disagree in length is truncated to the pairs
        that exist rather than padded with a `None` that would read as a measured zero. The
        packet's own `sample_count` is the authority on how long the series should be, and
        `correlation_basis.correlation_input` is the function that refuses a disagreement --
        this is a projection for a chart, not the correlation input.
        """
        if not isinstance(series, Mapping):
            return []
        dates = series.get("dates") or ()
        values = series.get("values") or ()
        return [{"date": date, "value": value} for date, value in zip(dates, values)]

    @staticmethod
    def _data_window(row: Mapping[str, Any], derived: Any) -> dict[str, Any]:
        """The PnL window, its size, and where the window came from.

        `smoothing` is read from the row rather than written as a literal. The column is
        `CHECK(smoothing = 'NONE')` and the contract types it as the literal `"NONE"`, so this
        is a projection of an enforced fact, not a promise this module is making (N-31).
        """
        source = derived.get("window_source") if isinstance(derived, Mapping) else None
        return {
            "start": _present(row.get("pnl_window_start")),
            "end": _present(row.get("pnl_window_end")),
            "observations": int(row.get("sample_count") or 0),
            "smoothing": str(row.get("smoothing") or "NONE"),
            "source": _present(source),
        }

    def _parent_entities(self, row: Mapping[str, Any]) -> dict[str, str]:
        """The ids a packet hangs off, as strings.

        The hypothesis is reached by walking child → parent → batch, because `ev_packet` does
        not carry one. Denormalising it onto the packet would be a second copy of a fact the
        batch already owns, and the copy is what goes stale when a batch is re-packed.
        """
        child_id = str(row.get("child_id") or "")
        parent_id = str(row.get("parent_id") or "")
        entities = {
            "child_id": child_id,
            "parent_id": parent_id,
            "preregistration_id": str(row.get("prereg_id") or ""),
        }
        hypothesis = self._hypothesis_for(parent_id)
        if hypothesis:
            entities["hypothesis_id"] = hypothesis
            entities["campaign_id"] = hypothesis
        alpha_id = row.get("alpha_id")
        if alpha_id:
            entities["alpha_id"] = str(alpha_id)
        return entities

    def _hypothesis_for(self, parent_id: str) -> str:
        """The `hypothesis_version_id` behind a parent, or `""` when the chain is broken."""
        if not parent_id:
            return ""
        parent = self.store.parent(parent_id)
        if parent is None:
            return ""
        batch = self.store.batch(str(parent.get("batch_id") or ""))
        return str((batch or {}).get("hypothesis_version_id") or "")

    @staticmethod
    def _packet_provenance(row: Mapping[str, Any], stored: Mapping[str, Any]) -> Provenance:
        """The packet's own provenance block, rebuilt from `provenance_json`.

        Rebuilt field by field against `Provenance`'s own names rather than splatted, so a
        future field in the stored blob cannot raise a `TypeError` in the UI's read path -- and
        the four hashed identifiers fall back to the packet's columns, which are the values the
        `packet_hash` actually attests to.
        """
        fields = {
            "entity_id": str(stored.get("entity_id") or row.get("packet_id") or UNKNOWN),
            "parent_id": stored.get("parent_id") or str(row.get("parent_id") or "") or None,
            "version": int(stored.get("version") or row.get("schema_version") or 1),
            "config_hash": str(stored.get("config_hash") or row.get("config_hash") or UNKNOWN),
            "rule_bundle_hash": str(
                stored.get("rule_bundle_hash") or row.get("rule_bundle_hash") or UNKNOWN
            ),
            "model_identity": stored.get("model_identity"),
            "status": str(stored.get("status") or UNKNOWN),
        }
        created = str(stored.get("created_at") or row.get("created_at") or "")
        if created:
            fields["created_at"] = created
        return Provenance(**fields)
