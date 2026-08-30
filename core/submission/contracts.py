"""§7.4/§9.6's submission data models: a classification, a board, a checklist, an approval.

The submission layer is where a candidate stops being a measurement and becomes something a
human is asked to act on, so every type here is shaped to keep two things visible that a
convenience default would erase:

- **`WARN_OS` is a third value, not a shade of pass.** `WeightVerdict` is B2's, reused rather
  than re-derived (§4.2, U-4): under 8% passes, 8–10% passes the *submission* gate and fails a
  *mandatory OS test*, 10% and over fails outright. `BoardView` therefore has no boolean
  `weight_ok`, because a boolean is where the band collapses — and §30.4's candidate at 0.091
  would read as a clean pass and waste a submission on a test it was always going to fail.
- **`Classification` holds a tuple of labels, not a label.** E-34's Power-Pool-and-hybrid case
  is `AMBIGUOUS` *with both*, and `AMBIGUOUS` is a value of the same enum rather than an
  exception, so a caller that ignores the ambiguity has to ignore it in writing. U-10's hybrid
  escape from the pure-Power-Pool bucket is recorded on the classification itself, because the
  bucket it escapes is a quota bucket and the escape is the reason the quota applies or not.
- **`Approval` has seven required fields and a hash over exactly those seven.** The field
  order and the hash both come from `core.b8_store` — `APPROVAL_FIELDS` and `approval_hash` —
  rather than being restated here. §32 case 229 asks for exactly one `sha256(` site in B8, and
  the deeper reason is that an approval whose application hash differs from its stored hash is
  an approval that cannot be validated against the row it produced.
- **`Checklist` items carry `checked` and a `by`, and the checklist carries no network.**
  §11.3 keeps `APPROVE_FINAL_SUBMISSION` inert permanently, and what it produces is text: tag
  `PowerPoolSelected`, paste a ≥100-character rationale, confirm the classification. The
  requirement numbers come from B1's `POWER_POOL` dict (`requires_tag`,
  `requires_rationale_chars`), so the checklist cannot drift from the platform fact it quotes.

`BoardView.submittable` deliberately does not exist. A board reports the ladder, the band, the
missing evidence, the classification and whether an approval currently binds; deciding to
submit is a human act in the platform's own UI (§18), and a property named `submittable` is
the first thing a future caller would branch on.

Pure: no clock, no store, no provider, no randomness. Timestamps arrive as arguments.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from ..b8_hash import digest
from ..b8_store import APPROVAL_FIELDS, approval_hash
from ..gates.contracts import LadderReport, WeightVerdict
from ..worldquant.capability_profile import ATOM, CITATIONS, OS_TESTS_MANDATORY, POWER_POOL
from ..worldquant.quota_model import BUCKETS, HYBRID_EXEMPT
from .errors import ApprovalIncomplete

__all__ = [
    "APPROVAL_FIELD_ORDER",
    "ATOM_MAX_DATASETS",
    "BOARD_CITATION",
    "CLASSIFICATION_CITATION",
    "HYBRID_EXEMPT_BUCKETS",
    "MANDATORY_OS_TESTS",
    "POWER_POOL_MAX_FIELDS",
    "POWER_POOL_MAX_OPERATORS",
    "PURE_POWER_POOL_BUCKETS",
    "RATIONALE_MIN_CHARS",
    "REQUIRED_TAG",
    "Approval",
    "BindingCheck",
    "BoardView",
    "Checklist",
    "ChecklistItem",
    "ClassLabel",
    "Classification",
    "MissingEvidence",
]

#: §4.2's two limits and the three bands they produce live in B2; this module reuses the
#: verdict type rather than any comparison of its own. Named here so a reader of the board
#: knows where the band came from without following the import.
BOARD_CITATION = "B8.md:§4.2 (weight band), §4.4 (OS pre-checks); U-4"

#: `2.md:2790` for the hybrid escape, `2.md:2787` and `2.md:4267` for the two caps tables.
CLASSIFICATION_CITATION = f"B8.md:§1.4 (U-10 hybrid escape); POWER_POOL {CITATIONS['POWER_POOL']}"

#: Read from B1, never retyped (U-16). `requires_tag` and `requires_rationale_chars` are the
#: two facts §11.3's checklist quotes, and quoting them from the profile means a platform
#: change lands in one place.
REQUIRED_TAG: str = str(POWER_POOL["requires_tag"])
RATIONALE_MIN_CHARS: int = int(POWER_POOL["requires_rationale_chars"])
POWER_POOL_MAX_OPERATORS: int = int(POWER_POOL["max_operators"])
POWER_POOL_MAX_FIELDS: int = int(POWER_POOL["max_data_fields"])
ATOM_MAX_DATASETS: int = int(ATOM["max_datasets"])

#: `9.md:1500`'s six, in B1's order. The battery pre-checks these; it never reports a result
#: for one (§3.1: "it pre-checks, the platform decides").
MANDATORY_OS_TESTS: tuple[str, ...] = tuple(OS_TESTS_MANDATORY)

#: U-10: a hybrid escapes the pure-Power-Pool bucket. Both tuples are read from B1's
#: `quota_model` so the classifier and the Quartermaster answer "which bucket" identically.
HYBRID_EXEMPT_BUCKETS: tuple[str, ...] = tuple(HYBRID_EXEMPT)
PURE_POWER_POOL_BUCKETS: tuple[str, ...] = tuple(
    name for name in BUCKETS if name.startswith("pure_power_pool")
)

#: §6.5's seven, in the order the hash covers them. Read from the store so the application
#: hash and the stored hash cannot disagree about the order.
APPROVAL_FIELD_ORDER: tuple[str, ...] = tuple(APPROVAL_FIELDS)


class ClassLabel(str, Enum):
    """The classifications a submission can carry, plus the two honest non-answers.

    `AMBIGUOUS` and `UNKNOWN` are members rather than exceptions because both are things the
    classifier is *supposed* to be able to say. `AMBIGUOUS` means the evidence supports more
    than one label and E-34 forbids picking; `UNKNOWN` means there was not enough evidence to
    support any, which is different from "Regular" — Regular is a positive finding about an
    alpha that uses more than one dataset and no Power Pool tag.
    """

    POWER_POOL = "POWER_POOL"
    ATOM = "ATOM"
    REGULAR = "REGULAR"
    AMBIGUOUS = "AMBIGUOUS"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class Classification:
    """§9.6's `Classification`: the labels the evidence supports, and why each one.

    ``labels`` is a tuple because more than one can hold at once — a single-dataset alpha
    inside Power Pool's caps is both `POWER_POOL` and `ATOM`, and `2.md:2790`'s hybrid is the
    case the platform itself names. ``verdict`` is `AMBIGUOUS` whenever more than one label
    survives, and the labels stay in the tuple: E-34 asks for both, and F-22 says "do not
    pick".

    ``quota_bucket`` is the bucket this classification consumes from, or `None` when the
    hybrid escape applies (U-10). `None` here means "not the pure-Power-Pool bucket", which is
    a different statement from "no quota at all" — the daily alpha bucket still applies, and
    the Quartermaster owns that.
    """

    verdict: ClassLabel
    labels: tuple[ClassLabel, ...]
    reasons: tuple[str, ...] = ()
    quota_bucket: str | None = None
    hybrid_escape: bool = False
    dataset_categories: tuple[str, ...] = ()
    operators: tuple[str, ...] = ()
    field_ids: tuple[str, ...] = ()
    citation: str = CLASSIFICATION_CITATION

    @property
    def ambiguous(self) -> bool:
        return self.verdict is ClassLabel.AMBIGUOUS

    @property
    def label_names(self) -> tuple[str, ...]:
        return tuple(label.value for label in self.labels)

    @property
    def hybrid_name(self) -> str | None:
        """The `POWER_POOL+ATOM`-style name B1's `HYBRID_EXEMPT` uses, when this is a hybrid.

        Built from the labels in `HYBRID_EXEMPT`'s own order rather than sorted, so the name
        this property produces is one that appears in B1's tuple verbatim or not at all.
        """
        if len(self.labels) < 2:
            return None
        order = ("POWER_POOL", "ATOM", "REGULAR")
        names = tuple(name for name in order if name in self.label_names)
        candidate = "+".join(names)
        return candidate if candidate in HYBRID_EXEMPT_BUCKETS else None


@dataclass(frozen=True)
class MissingEvidence:
    """One thing the board could not read, named. E-5's "enumerated" is this type.

    A board over a packet whose nineteen record sets are all `MISSING` has to show *what* is
    missing rather than a shorter ladder: the difference between "step 8 failed" and "step 8
    was never evaluated because the SubUniverse record set is absent" is the difference
    between tuning an alpha and fetching a file.
    """

    what: str
    why: str
    blocks: tuple[str, ...] = ()


@dataclass(frozen=True)
class BoardView:
    """§9.6's `BoardView`: the gap analysis a human reads before deciding anything.

    Holds the ladder report unmodified rather than a flattened summary of it. Every field
    below is either read off the report, read off the classification, or a named absence —
    nothing on a board is computed twice, because a board that re-derived `clears_at` would
    eventually disagree with the report it displays.

    ``weight_band`` is B2's `WeightVerdict` and is never reduced to a boolean (§3.1: the board
    "must not collapse `WARN_OS` into `PASS`"). ``approval`` is the approval that *currently*
    binds, or `None`; a stale one is not shown as binding, because `live_approval` matches on
    all four of candidate, expression, configuration and rule version.
    """

    candidate_id: str
    ladder: LadderReport
    classification: Classification
    missing: tuple[MissingEvidence, ...] = ()
    checklist: "Checklist | None" = None
    approval: "Approval | None" = None
    binding: "BindingCheck | None" = None
    reasons: tuple[str, ...] = ()
    citation: str = BOARD_CITATION

    @property
    def weight_band(self) -> WeightVerdict:
        """B2's three-valued band, straight off the ladder report."""
        return self.ladder.weight_band

    @property
    def warns_os(self) -> bool:
        """True in the 8–10% band. Named for the warning, not for a pass."""
        return self.weight_band is WeightVerdict.WARN_OS

    @property
    def clears_at(self) -> str | None:
        """`None` and `"0.75"` are different facts (E-19) and stay different here."""
        return self.ladder.clears_at

    @property
    def first_failure(self) -> int | None:
        return self.ladder.first_failure

    @property
    def gaps(self) -> tuple[str, ...]:
        """Each failing step as `"<index> <name>: <remedy>"`, in platform order.

        The remedy is B1's string, carried through from the report verbatim (E-20). A board
        that reflowed it would be quoting the platform inexactly on the one screen where a
        human decides whether the platform's words apply.
        """
        return tuple(
            f"{step.index} {step.name}: {step.remedy or '(no remedy recorded)'}"
            for step in self.ladder.failures
        )

    @property
    def not_evaluated(self) -> tuple[int, ...]:
        return tuple(step.index for step in self.ladder.steps if not step.evaluated)

    @property
    def approved(self) -> bool:
        """True only when an approval binds *and* revalidation found nothing changed.

        Two conditions because either alone is a lie the UI would tell: an approval row with
        no revalidation is yesterday's signature, and a passing revalidation with no row is a
        candidate nobody approved.
        """
        return self.approval is not None and self.binding is not None and self.binding.valid


@dataclass(frozen=True)
class ChecklistItem:
    """One step of §11.3's human procedure.

    ``instruction`` is the text a person reads and ``verifies`` names what it is for, so a
    completed checklist is auditable against the requirement rather than against a memory of
    what the tick meant. ``checked_by`` is on the item and not only on the checklist: two
    people can split the procedure, and recording one name for both halves would be a record
    of something that did not happen.
    """

    key: str
    instruction: str
    verifies: str
    checked: bool = False
    checked_by: str | None = None
    checked_at: str | None = None
    detail: str = ""

    @property
    def as_row(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "instruction": self.instruction,
            "verifies": self.verifies,
            "checked": bool(self.checked),
            "checked_by": self.checked_by,
            "checked_at": self.checked_at,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class Checklist:
    """§9.6's `Checklist`: text for a human, produced without touching a network.

    ``checklist_id`` is derived from the candidate and the items so re-issuing the same
    procedure for the same candidate collapses onto one row (§22), while a *changed* procedure
    — a classification that moved, a new requirement — gets its own id and its own row.

    ``complete`` is computed from the items, never stored as an independent flag. A checklist
    that carried both a `complete` boolean and a list of items would eventually carry a `True`
    beside an unchecked item, and `sb_tag_checklist` refuses exactly that pairing in SQL.
    """

    candidate_id: str
    items: tuple[ChecklistItem, ...]
    classification: ClassLabel = ClassLabel.UNKNOWN
    issued_at: str | None = None
    completed_by: str | None = None
    completed_at: str | None = None
    reasons: tuple[str, ...] = ()

    @property
    def item_count(self) -> int:
        return len(self.items)

    @property
    def unchecked(self) -> tuple[str, ...]:
        return tuple(item.key for item in self.items if not item.checked)

    @property
    def unchecked_count(self) -> int:
        return len(self.unchecked)

    @property
    def complete(self) -> bool:
        return bool(self.items) and not self.unchecked

    @property
    def checklist_id(self) -> str:
        """`chk-` plus a digest over the candidate and the procedure's shape.

        Over the *keys and instructions*, not over the checked flags: ticking an item does not
        make it a different procedure, and an id that changed as the boxes were ticked would
        open a new row per tick.
        """
        material = {
            "candidate_id": str(self.candidate_id),
            "classification": self.classification.value,
            "items": [[item.key, item.instruction] for item in self.items],
        }
        return "chk-" + digest(material).split(":", 1)[-1][:12]

    @property
    def rows(self) -> list[dict[str, Any]]:
        return [item.as_row for item in self.items]


@dataclass(frozen=True)
class Approval:
    """§6.5's seven fields, all required, plus the hash over exactly those seven.

    Validated at construction, which is what "there is no partial approval" means in a type
    system: a `None` or a whitespace-only value in any of the seven raises `ApprovalIncomplete`
    naming the field, so there is no moment at which a half-bound `Approval` exists to be
    passed somewhere. Six fields is not an approval waiting for a seventh — it is not an
    approval.

    ``approval_hash`` is computed by `core.b8_store.approval_hash`, not here. One
    implementation, because the hash is the stored row's primary key: a second spelling of the
    same seven values would let the same approval bind twice and let a revalidation recompute
    miss the row it was checking. It **binds; it does not authenticate** — §6.5 is explicit
    that calling it a signature in the UI would be a security lie, which is why nothing on this
    type is named `signature`.

    ``kind`` distinguishes an approval from a withdrawal, matching `sb_approval.kind`, because
    §7.2's withdrawal is a new row rather than an erasure. A withdrawal must differ from what it
    withdraws in at least `approved_at`; the store refuses the collision, and the reason is that
    seven identical values hash to the same primary key.
    """

    user_identity: str
    candidate_id: str
    expression_hash: str
    configuration_hash: str
    rule_version: str
    evidence_packet_hash: str
    approved_at: str
    kind: str = "APPROVAL"
    supersedes_hash: str | None = None
    reasons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        missing = tuple(
            name for name in APPROVAL_FIELD_ORDER
            if not str(getattr(self, name, "") or "").strip()
        )
        if missing:
            raise ApprovalIncomplete(
                "there is no partial approval; §6.5's seven fields are all required and "
                f"{', '.join(missing)} " + ("is" if len(missing) == 1 else "are") + " blank",
                reason_code="APPROVAL_INCOMPLETE",
                missing=",".join(missing),
                candidate_id=str(self.candidate_id or "(blank)"),
            )

    @property
    def fields(self) -> dict[str, str]:
        """The seven, in `APPROVAL_FIELD_ORDER`, as the store's `bind_approval` wants them."""
        return {name: str(getattr(self, name)) for name in APPROVAL_FIELD_ORDER}

    @property
    def approval_hash(self) -> str:
        """§6.5's hash, from the store's one implementation."""
        return approval_hash(self.fields)

    @property
    def withdrawal(self) -> bool:
        return str(self.kind).upper() == "WITHDRAWAL"

    def as_row(self, *, recorded_at: str) -> dict[str, Any]:
        """The row shape, with the writer's clock supplied by the caller that owns one."""
        row = dict(self.fields)
        row.update(
            approval_hash=self.approval_hash,
            kind=str(self.kind),
            supersedes_hash=self.supersedes_hash,
            recorded_at=str(recorded_at),
        )
        return row


@dataclass(frozen=True)
class BindingCheck:
    """The result of revalidating an approval against the artefact as it is *now* (§10.3).

    ``changed`` names every field that moved, in `APPROVAL_FIELD_ORDER`, with its approved and
    current values. A check that returned only a boolean would answer "may this submission
    proceed" and lose the far more useful "the configuration changed after you approved it" —
    and F-23 asks for the field by name.

    ``valid`` is `False` whenever anything changed **or** a current value could not be read.
    An unreadable current value is not a match: revalidation that treats "could not compute the
    expression hash" as "unchanged" is revalidation that passes hardest when the system knows
    least.
    """

    approval_hash: str
    valid: bool
    changed: tuple[tuple[str, str | None, str | None], ...] = ()
    unreadable: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    withdrawn: bool = False

    @property
    def changed_fields(self) -> tuple[str, ...]:
        return tuple(name for name, _approved, _current in self.changed)

    @property
    def first_changed(self) -> str | None:
        """The earliest field in `APPROVAL_FIELD_ORDER` that moved, for a one-line message."""
        for name in APPROVAL_FIELD_ORDER:
            if name in self.changed_fields:
                return name
        return None

