"""B8's submission layer: a board, a classification, a checklist, an approval — and no `submit`.

Import order in this file is shallow-to-deep: `errors` depends on nothing in B8, `contracts`
depends on it plus B1's profile, B2's weight verdict and the store's `APPROVAL_FIELDS`, and the
four working modules depend on `contracts`. Nothing re-exported here imports a provider, an HTTP
client or a clock — §3.2 lists `classifier` and `tag_checklist` on its purity list, and a test
walks the transitive imports of `board` to prove it.

**§9.6's closing line is a property of this package, not a policy applied to it:** "There is no
`submit()` in B8. Not disabled, not gated, not behind a flag. Absent." There is nothing here that
sends, posts, publishes or transmits, and the cheapest way to keep that true is to have nothing
to remove. §18's authorisation table has one row for submitting an alpha to WorldQuant and the
answer in it is *nobody, from any code path in this system*.

Four things this package can do, and the shape each one takes:

- `build_board` returns a description of a gap, with B2's three-valued weight band never
  collapsed and every unreadable thing enumerated (E-5, §30.4).
- `classify_alpha` returns every label the evidence supports and `AMBIGUOUS` when more than one
  does. It does not pick (E-34, F-22).
- `build_tag_checklist` returns text for a human, because §11.3 keeps `APPROVE_FINAL_SUBMISSION`
  inert permanently and text is what this system can honestly produce.
- `bind_approval` binds a human's authority over exactly seven fields, and `validate_approval`
  refuses to carry that authority onto a changed artefact (§10.3, F-23).

`submission_ledger` is the only module in this package that writes, and it is deliberately **not**
re-exported, following `gate_ledger`, `council_ledger`, `decision_journal`, `sweep_ledger` and
`strategy_ledger`. `from core.submission import record_approval` raises `ImportError` on purpose:
a caller that persists an approval imports `core.submission.submission_ledger` and says so in its
import line, where a reviewer can see it.
"""

from __future__ import annotations

from .approval import (
    APPROVAL_CITATION,
    INVALIDATING_FIELDS,
    bind_approval,
    current_fields,
    refuse_a_machine_approving,
    revalidate,
    validate_approval,
    withdraw_approval,
)
from .board import build_board, missing_evidence, missing_record_sets, weight_note
from .classifier import (
    POWER_POOL_EXCLUDED_OPERATORS,
    PURE_POWER_POOL_BUCKET,
    atom_eligible,
    classify_alpha,
    power_pool_eligible,
    quota_bucket_for,
)
from .contracts import (
    APPROVAL_FIELD_ORDER,
    ATOM_MAX_DATASETS,
    BOARD_CITATION,
    CLASSIFICATION_CITATION,
    HYBRID_EXEMPT_BUCKETS,
    MANDATORY_OS_TESTS,
    POWER_POOL_MAX_FIELDS,
    POWER_POOL_MAX_OPERATORS,
    PURE_POWER_POOL_BUCKETS,
    RATIONALE_MIN_CHARS,
    REQUIRED_TAG,
    Approval,
    BindingCheck,
    BoardView,
    Checklist,
    ChecklistItem,
    Classification,
    ClassLabel,
    MissingEvidence,
)
from .errors import (
    ApprovalIncomplete,
    ApprovalInvalidated,
    ApprovalNotHuman,
    ChecklistIncomplete,
    SubmissionError,
)
from .tag_checklist import (
    CHECKLIST_CITATION,
    ITEM_KEYS,
    build_tag_checklist,
    check_item,
    complete_checklist,
    rationale_ok,
)

__all__ = [
    "APPROVAL_CITATION",
    "APPROVAL_FIELD_ORDER",
    "ATOM_MAX_DATASETS",
    "BOARD_CITATION",
    "CHECKLIST_CITATION",
    "CLASSIFICATION_CITATION",
    "HYBRID_EXEMPT_BUCKETS",
    "INVALIDATING_FIELDS",
    "ITEM_KEYS",
    "MANDATORY_OS_TESTS",
    "POWER_POOL_EXCLUDED_OPERATORS",
    "POWER_POOL_MAX_FIELDS",
    "POWER_POOL_MAX_OPERATORS",
    "PURE_POWER_POOL_BUCKET",
    "PURE_POWER_POOL_BUCKETS",
    "RATIONALE_MIN_CHARS",
    "REQUIRED_TAG",
    "Approval",
    "ApprovalIncomplete",
    "ApprovalInvalidated",
    "ApprovalNotHuman",
    "BindingCheck",
    "BoardView",
    "Checklist",
    "ChecklistIncomplete",
    "ChecklistItem",
    "ClassLabel",
    "Classification",
    "MissingEvidence",
    "SubmissionError",
    "atom_eligible",
    "bind_approval",
    "build_board",
    "build_tag_checklist",
    "check_item",
    "classify_alpha",
    "complete_checklist",
    "current_fields",
    "missing_evidence",
    "missing_record_sets",
    "power_pool_eligible",
    "quota_bucket_for",
    "rationale_ok",
    "refuse_a_machine_approving",
    "revalidate",
    "validate_approval",
    "weight_note",
    "withdraw_approval",
]
