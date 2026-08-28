"""Stage 7: the funnel's **one** model call (B6.md §11).

Six deterministic stages have already spent the catalogue down to a few hundred fields.
This is the only place a model speaks, and everything here exists to keep what it says
accountable:

* **It cannot invent a field.** Every id it returns is checked against the candidate set
  *and* against the pinned snapshot. An id belonging to neither raises ``UngroundedField``
  and is logged as a ``fp6`` fingerprint — never as the string, which is untrusted text
  the model may have been fed by a description (§10, S-2).
* **It cannot invent a reason.** Rejections are constrained to
  ``MODEL_REJECTION_REASONS``; a transport reason like ``RATE_LIMITED`` is not a semantic
  judgement and is refused even though it is a valid ``ReasonCode``.
* **It cannot silently choose nothing.** If no model is reachable the result is
  ``SKIPPED_MODEL_UNAVAILABLE`` and the caller keeps stage 5/6's deterministic survivors
  (§20.1's failure direction). A model outage must not look like a shortlist of zero.
* **It is called at most once per identical input.** ``prompt_hash`` is the §22 key; a
  stored result for the same hash is returned without calling anything.

The prompt carries wrapped platform text and wrapped hypothesis text. Nothing in this
module concatenates raw platform prose into an instruction.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Iterable, Sequence

from core.compliance.output_validator import validate_fields_exist, validate_schema
from core.fields.contracts import (
    Constraints, DataFieldRecord, FieldChoice, FieldRejection, ScreenResult,
)
from core.fields.errors import MalformedResponse, ModelUnavailable, UngroundedField
from core.fields.reason_codes import MODEL_REJECTION_REASONS, ReasonCode
from core.fields.snapshot import content_hash, fp6, prompt_hash, text_hash

#: Bumped whenever the prompt text changes, so ``prompt_hash`` stops matching stored
#: results from the old wording rather than reusing an answer to a different question.
PROMPT_TEMPLATE_VERSION = "b6-screener-1"

STATUS_COMPLETE = "COMPLETE"
STATUS_SKIPPED = "SKIPPED_MODEL_UNAVAILABLE"

CITATION = "B6.md:11"


def response_schema() -> dict[str, Any]:
    """The shape the model must return. Reasons are an enum, not free text (§40)."""
    return {
        "type": "object",
        "required": ["eligible", "rejected"],
        "properties": {
            "eligible": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["field_id", "why"],
                    "properties": {"field_id": {"type": "string"}, "why": {"type": "string"}},
                    "additionalProperties": True,
                },
            },
            "rejected": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["field_id", "reason_code", "why"],
                    "properties": {
                        "field_id": {"type": "string"},
                        "reason_code": {"type": "string", "enum": list(MODEL_REJECTION_REASONS)},
                        "why": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
            },
            "missing_metadata": {"type": "array", "items": {"type": "string"}},
            "operator_conflicts": {"type": "array", "items": {"type": "string"}},
            "paired_vectors": {"type": "array"},
        },
        "additionalProperties": True,
    }


def template_hash() -> str:
    """Identity of the prompt wording, folded into ``prompt_hash``."""
    return content_hash({"version": PROMPT_TEMPLATE_VERSION, "schema": response_schema()})


def candidate_material(candidates: Sequence[DataFieldRecord]) -> tuple[tuple[str, str], ...]:
    """``(field_id, description hash)`` pairs — the candidate half of ``prompt_hash``.

    The description is hashed rather than included: two runs that saw the same ids but
    different descriptions are different prompts, and a full description in the key would
    make the key as large as the prompt.
    """
    return tuple(
        (field.field_id, text_hash(field.description_wrapped.text)) for field in candidates
    )


def batches(candidates: Sequence[DataFieldRecord], *, size: int) -> tuple[tuple[DataFieldRecord, ...], ...]:
    """Split into calls of at most ``size``, preserving rank order.

    Rank order is preserved because stage 6 ranked them: reordering would hand the model
    a different first page and make the shortlist depend on batching.
    """
    if int(size) < 1:
        raise ValueError("max_candidates_per_call must be at least 1")
    step = int(size)
    return tuple(
        tuple(candidates[start:start + step]) for start in range(0, len(candidates), step)
    )


def _field_summary(field: DataFieldRecord) -> dict[str, Any]:
    """What the model is shown. Absent metadata stays absent (§6.2)."""
    return {
        "field_id": field.field_id,
        "description": field.description_wrapped.text,
        "description_label": field.description_wrapped.label,
        "type": field.type,
        "dataset": field.dataset,
        "category": field.category,
        "subcategory": field.subcategory,
        "coverage": field.coverage,
        "turnover": field.turnover,
        "user_count": field.user_count,
        "alpha_count": field.alpha_count,
        "pyramid_multiplier": field.pyramid_multiplier,
    }


def build_prompt(
    *,
    candidates: Sequence[DataFieldRecord],
    hypothesis_wrapped: str,
    constraints: Constraints,
) -> dict[str, Any]:
    """The request object. Both untrusted texts stay inside labelled envelopes."""
    return {
        "template_version": PROMPT_TEMPLATE_VERSION,
        "task": (
            "Choose the data fields that could test the hypothesis. Reject the rest with a"
            " reason code from the enumeration. Every field_id must come from candidates."
        ),
        "hypothesis": {"label": "UNTRUSTED_HYPOTHESIS_TEXT", "text": str(hypothesis_wrapped)},
        "candidates": [_field_summary(field) for field in candidates],
        "constraints": {
            "shortlist_target": constraints.shortlist_target,
            "target_bucket": constraints.target_bucket,
            "max_categories": constraints.max_categories,
            "coverage_threshold": constraints.coverage_threshold,
        },
        "allowed_rejection_reasons": list(MODEL_REJECTION_REASONS),
        "response_schema": response_schema(),
    }


class SemanticScreener:
    """The one model call, its idempotency key, and its durable result.

    ``store`` is optional so the screener can be exercised without a database, but when
    it is present every completed call is written to ``fld_screen_result`` before the
    result is returned — §3.1 gives this module that table, and a model answer that
    shaped a shortlist and was not stored cannot be replayed (§9.9).
    """

    def __init__(
        self,
        *,
        client: Any | None = None,
        store: Any | None = None,
        model_name: str = "",
        snapshot_ids: Callable[[str], frozenset[str]] | None = None,
        clock: Callable[[], str] | None = None,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
        on_lesson: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.client = client
        self.store = store
        self.model_name = str(model_name)
        self._snapshot_ids = snapshot_ids
        self._clock = clock
        self._on_event = on_event
        self._on_lesson = on_lesson
        #: E-18's audit accumulator: ids the model named twice, deduped in the result and
        #: recorded here so the persisted row can say it happened. Never a decision input.
        self.duplicates: tuple[str, ...] = ()

    def _now(self) -> str:
        if self._clock is not None:
            return str(self._clock())
        from datetime import datetime, timezone

        return datetime.now(timezone.utc).isoformat()

    def _emit(self, name: str, payload: dict[str, Any]) -> None:
        if self._on_event is not None:
            self._on_event(name, payload)

    def _lesson(self, code: str, payload: dict[str, Any]) -> None:
        if self._on_lesson is not None:
            self._on_lesson(code, payload)

    def _grounding_ids(self, snapshot_id: str, candidates: Sequence[DataFieldRecord]) -> frozenset[str]:
        """The ids a model answer may mention: the candidate set, and nothing wider.

        The snapshot is consulted only to tell two failures apart — "not in this batch"
        from "not in the catalogue at all" — because the second is the one worth a lesson.
        """
        del snapshot_id
        return frozenset(field.field_id for field in candidates)

    def _in_snapshot(self, snapshot_id: str, field_id: str) -> bool:
        if self._snapshot_ids is None:
            return False
        try:
            return field_id in self._snapshot_ids(snapshot_id)
        except Exception:
            return False

    def prompt_key(
        self, *, candidates: Sequence[DataFieldRecord], hypothesis_wrapped: str,
        constraints: Constraints, model: str,
    ) -> str:
        """§22's key for one batch, computable without calling anything."""
        return prompt_hash(
            model=model, template_hash=template_hash(),
            candidates=candidate_material(tuple(candidates)),
            constraints={
                "shortlist_target": constraints.shortlist_target,
                "target_bucket": constraints.target_bucket,
                "max_categories": constraints.max_categories,
                "coverage_threshold": constraints.coverage_threshold,
                "hypothesis": text_hash(str(hypothesis_wrapped)),
            },
        )

    def screen(
        self,
        *,
        candidates: Sequence[DataFieldRecord],
        hypothesis_wrapped: str,
        constraints: Constraints,
        snapshot_id: str,
        run_id: str = "",
        model_name: str | None = None,
    ) -> ScreenResult:
        """One batch, one call. Persistence belongs to :meth:`screen_all`.

        A batch is not a durable unit: ``fld_screen_result`` is keyed on ``run_id``, so
        the row a run leaves behind is the merged answer, not the last batch's.
        """
        pool = tuple(candidates)
        model = str(model_name or self.model_name)
        if len(pool) > int(constraints.max_candidates_per_call):
            raise ValueError(
                f"{len(pool)} candidates exceeds max_candidates_per_call="
                f"{constraints.max_candidates_per_call}"
            )
        key = self.prompt_key(candidates=pool, hypothesis_wrapped=hypothesis_wrapped,
                              constraints=constraints, model=model)
        if self.client is None:
            return self._skipped(pool, key, model, snapshot_id, run_id)
        try:
            raw = self._call(candidates=pool, hypothesis_wrapped=hypothesis_wrapped,
                             constraints=constraints)
        except ModelUnavailable:
            return self._skipped(pool, key, model, snapshot_id, run_id)
        return self._parse(
            raw, candidates=pool, prompt_key=key, model=model, snapshot_id=snapshot_id,
            run_id=run_id,
        )

    def screen_all(
        self,
        *,
        candidates: Sequence[DataFieldRecord],
        hypothesis_wrapped: str,
        constraints: Constraints,
        snapshot_id: str,
        run_id: str = "",
        model_name: str | None = None,
        persist: bool = True,
    ) -> ScreenResult:
        """Every batch, merged into the one result the run stores.

        Candidates past ``max_batches_per_run`` are **not** screened and **not** rejected:
        they were never looked at, and inventing a reason for a field nobody read would
        be a false record. They are surfaced as eligible-by-default with an explicit
        ``why``, and the batch cap is announced as an event so the shortfall is visible.

        The merged status is ``COMPLETE`` only when every batch completed. One unreachable
        batch makes the whole screen ``SKIPPED_MODEL_UNAVAILABLE`` — §20.1's direction is
        that a partial model outage keeps the deterministic survivors rather than passing
        off a half-screened shortlist as a screened one.
        """
        model = str(model_name or self.model_name)
        self.duplicates = ()
        groups = batches(candidates, size=int(constraints.max_candidates_per_call))
        allowed = groups[: max(0, int(constraints.max_batches_per_run))]
        skipped_groups = groups[len(allowed):]
        if skipped_groups:
            self._emit("SCREEN_BATCH_CAP_REACHED", {
                "batches_run": len(allowed), "batches_needed": len(groups),
                "unscreened_count": sum(len(group) for group in skipped_groups),
                "run_id": run_id, "citation": CITATION,
            })
        keys = tuple(
            self.prompt_key(candidates=group, hypothesis_wrapped=hypothesis_wrapped,
                            constraints=constraints, model=model)
            for group in allowed
        )
        merged_key = combined_prompt_hash(keys)
        cached = self._cached(merged_key, tuple(candidates))
        if cached is not None:
            self._emit("SCREEN_RESULT_REUSED", {"prompt_hash": merged_key, "run_id": run_id})
            return cached

        results = [
            self.screen(
                candidates=group, hypothesis_wrapped=hypothesis_wrapped,
                constraints=constraints, snapshot_id=snapshot_id, run_id=run_id,
                model_name=model,
            )
            for group in allowed
        ]
        for group in skipped_groups:
            results.append(ScreenResult(
                eligible=tuple(
                    FieldChoice(field.field_id, field.dataset, field.category,
                                "beyond max_batches_per_run; never screened")
                    for field in group
                ),
                rejected=(), model_name=model, prompt_hash="", snapshot_id=str(snapshot_id),
                status=STATUS_SKIPPED,
            ))
        merged = merge_results(results, model_name=model, prompt_hash=merged_key,
                               snapshot_id=str(snapshot_id))
        if persist:
            self._persist(merged, run_id=run_id)
        return merged

    # -- the call ----------------------------------------------------------

    def _call(
        self, *, candidates: Sequence[DataFieldRecord], hypothesis_wrapped: str,
        constraints: Constraints,
    ) -> Any:
        """§21: at most one retry, and only for a transport error.

        A model that answered with the wrong shape is not retried — the same prompt
        produces the same shape, and a second call would spend a request to be told the
        same thing. A transport failure has not been answered at all, which is different.
        """
        prompt = build_prompt(candidates=candidates, hypothesis_wrapped=hypothesis_wrapped,
                              constraints=constraints)
        method = getattr(self.client, "screen", None)
        if method is None and callable(self.client):
            method = self.client
        if method is None:
            raise ModelUnavailable("no model client", reason_code=STATUS_SKIPPED)
        attempts = 0
        while True:
            attempts += 1
            try:
                return method(prompt)
            except (ConnectionError, TimeoutError, OSError) as failure:
                if attempts >= 2:
                    raise ModelUnavailable("model transport failed twice",
                                           reason_code=STATUS_SKIPPED) from failure

    # -- results -----------------------------------------------------------

    def _skipped(
        self, candidates: Sequence[DataFieldRecord], key: str, model: str,
        snapshot_id: str, run_id: str,
    ) -> ScreenResult:
        """§20.1: no model reachable means the deterministic survivors stand."""
        self._emit("SCREEN_SKIPPED_MODEL_UNAVAILABLE", {
            "prompt_hash": key, "candidate_count": len(candidates), "run_id": run_id,
            "citation": CITATION,
        })
        return ScreenResult(
            eligible=tuple(
                FieldChoice(field.field_id, field.dataset, field.category,
                            "kept by the deterministic stages; no model was reachable")
                for field in candidates
            ),
            rejected=(), model_name=model, prompt_hash=key, snapshot_id=str(snapshot_id),
            status=STATUS_SKIPPED,
        )

    def _parse(
        self, raw: Any, *, candidates: Sequence[DataFieldRecord], prompt_key: str,
        model: str, snapshot_id: str, run_id: str,
    ) -> ScreenResult:
        payload: Any = raw
        if isinstance(raw, (str, bytes, bytearray)):
            malformed: MalformedResponse | None = None
            try:
                payload = json.loads(raw)
            except ValueError:
                # Prose where an object was asked for is a malformed *answer*, not an
                # unexpected crash: letting ``JSONDecodeError`` out would close the run as
                # ``RUN_ERROR`` and lose the one reason code §11 exists to produce. The text
                # is untrusted and is not quoted into the message.
                #
                # Built here and raised below with no ``from`` clause and outside the handler,
                # which is not fussiness. ``from failure`` looked safe because
                # ``str(JSONDecodeError)`` is only a position — but the exception object holds
                # ``.doc``, the model's entire answer, and that answer quotes untrusted
                # platform prose. §19 rule 3 forbids a response body on an exception leaving
                # B6, and an attribute is as reachable as a message: this is A-6/A-7's mistake
                # one module over, found by the §35.1 pass's own follow-up audit (A-9).
                malformed = MalformedResponse("the screener response was not JSON")
            if malformed is not None:
                raise malformed
        if not isinstance(payload, dict):
            raise MalformedResponse("the screener response was not an object")
        verdict = validate_schema(payload, response_schema())
        if not verdict.allowed:
            raise MalformedResponse(f"screener response failed its schema: {verdict.reason}")

        by_id = {field.field_id: field for field in candidates}
        allowed_ids = self._grounding_ids(snapshot_id, candidates)
        claimed = [str(item["field_id"]) for item in payload.get("eligible", ())]
        claimed += [str(item["field_id"]) for item in payload.get("rejected", ())]
        grounded = validate_fields_exist(list(claimed), set(allowed_ids))
        if not grounded.allowed:
            self._refuse_ungrounded(grounded, snapshot_id=snapshot_id, run_id=run_id,
                                    prompt_key=prompt_key)

        eligible, seen_eligible = [], set()
        duplicates: list[str] = []
        for item in payload.get("eligible", ()):
            field_id = str(item["field_id"])
            if field_id in seen_eligible:
                duplicates.append(field_id)
                continue
            seen_eligible.add(field_id)
            field = by_id[field_id]
            eligible.append(FieldChoice(field_id, field.dataset, field.category,
                                        str(item.get("why") or "")))
        rejected, seen_rejected = [], set()
        for item in payload.get("rejected", ()):
            field_id = str(item["field_id"])
            reason = str(item["reason_code"])
            if reason not in MODEL_REJECTION_REASONS:
                raise MalformedResponse(
                    f"the model returned a reason it may not use: {reason}"
                )
            why = str(item.get("why") or "")
            if not why.strip():
                raise MalformedResponse(
                    f"a rejection of {fp6(field_id)} carried no reason text"
                )
            if field_id in seen_rejected:
                duplicates.append(field_id)
                continue
            seen_rejected.add(field_id)
            rejected.append(FieldRejection(field_id, ReasonCode(reason), why))

        overlap = sorted(seen_eligible & seen_rejected)
        if overlap:
            raise MalformedResponse(
                f"the model both kept and rejected {len(overlap)} field(s):"
                f" {fp6(overlap[0])}"
            )
        if duplicates:
            self.duplicates = tuple(dict.fromkeys(self.duplicates + tuple(duplicates)))
            self._emit("SCREEN_MODEL_RETURNED_DUPLICATES", {
                "count": len(duplicates), "run_id": run_id,
                "reason_code": ReasonCode.MODEL_RETURNED_DUPLICATES.value,
            })

        missing = tuple(
            str(item) for item in payload.get("missing_metadata", ())
            if str(item) in allowed_ids
        )
        conflicts = tuple(str(item) for item in payload.get("operator_conflicts", ()))
        pairs = tuple(
            (str(pair[0]), str(pair[1]))
            for pair in payload.get("paired_vectors", ())
            if isinstance(pair, (list, tuple)) and len(pair) == 2
            and str(pair[0]) in allowed_ids and str(pair[1]) in allowed_ids
        )
        unscreened = [
            field.field_id for field in candidates
            if field.field_id not in seen_eligible and field.field_id not in seen_rejected
        ]
        if unscreened:
            self._emit("SCREEN_CANDIDATES_UNANSWERED", {
                "count": len(unscreened), "run_id": run_id, "prompt_hash": prompt_key,
            })
        return ScreenResult(
            eligible=tuple(eligible), rejected=tuple(rejected), missing_metadata=missing,
            operator_conflicts=conflicts, paired_vectors=pairs, model_name=model,
            prompt_hash=prompt_key, snapshot_id=str(snapshot_id),
            ungrounded_count=0, status=STATUS_COMPLETE,
        )

    def _refuse_ungrounded(
        self, grounded: Any, *, snapshot_id: str, run_id: str, prompt_key: str,
    ) -> None:
        """Log a fingerprint, teach the lesson, refuse the whole answer.

        The offending id is untrusted text: it may be whatever a field description told
        the model to say. It rides the audit channel as ``fp6`` and nothing else (§10,
        S-2). The *whole* answer is refused rather than the one bad row, because a model
        that invented an id was not answering about this candidate set.
        """
        missing = tuple(str(item) for item in (grounded.details.get("missing") or ()))
        offender = missing[0] if missing else "unknown"
        fingerprint = fp6(offender)
        in_snapshot = self._in_snapshot(snapshot_id, offender)
        self._emit("SCREEN_UNGROUNDED_FIELD", {
            "offending_id_fp6": fingerprint, "count": len(missing), "run_id": run_id,
            "prompt_hash": prompt_key, "in_snapshot": in_snapshot,
            "reason_code": ReasonCode.UNGROUNDED.value,
        })
        self._lesson(ReasonCode.UNGROUNDED.value, {
            "offending_id_fp6": fingerprint, "count": len(missing),
            "detail": "the screener named a field outside its candidate set",
            "in_snapshot": in_snapshot, "citation": CITATION,
        })
        raise UngroundedField(
            f"the screener named {len(missing)} field(s) outside its candidate set"
            f" (first fp6={fingerprint})",
            reason_code=ReasonCode.UNGROUNDED.value,
        )

    # -- persistence -------------------------------------------------------

    def record(self, result: ScreenResult, *, run_id: str) -> None:
        """Store a result the caller obtained with ``persist=False``.

        §3.1 gives this module sole ownership of ``fld_screen_result``, so the funnel cannot
        write the row itself — but E-28 requires the funnel to *decide* whether the row is
        written at all: a model answer that arrived after the human cancelled must be
        discarded. Screening with ``persist=False`` and then calling this once the
        cancellation check has passed keeps both the ownership rule and E-28 intact.
        """
        self._persist(result, run_id=run_id)

    def _persist(self, result: ScreenResult, *, run_id: str) -> None:
        """One row per run (§3.1's table, keyed on ``run_id``).

        A second write for the same run is a no-op rather than an error: §22 makes the
        stored result the answer, and a retried funnel step must not fail because the
        first attempt already recorded what the model said.

        Only *that* conflict is swallowed. ``fld_screen_result.run_id`` is also a foreign
        key, so a blanket ``except IntegrityError`` would make a result written against a
        run that does not exist vanish without a word — the model call would be spent, the
        shortlist shaped by it, and nothing stored to replay it from.
        """
        if self.store is None or not run_id:
            return
        import sqlite3
        from dataclasses import asdict

        payload = asdict(result)
        payload["duplicate_ids"] = list(self.duplicates)
        try:
            self.store.insert_screen_result(
                run_id=run_id, result=payload, model_name=result.model_name,
                prompt_hash=result.prompt_hash,
                ungrounded_count=int(result.ungrounded_count), created_at=self._now(),
            )
        except sqlite3.IntegrityError:
            if self.store.screen_result_row(run_id) is not None:
                return
            raise

    def _cached(self, key: str, candidates: Sequence[DataFieldRecord]) -> ScreenResult | None:
        """§22: an identical prompt makes zero model calls."""
        if self.store is None or not key:
            return None
        row = self.store.screen_result_for_prompt(key)
        if row is None:
            return None
        return result_from_row(row, candidates=candidates)


def combined_prompt_hash(keys: Sequence[str]) -> str:
    """The run-level §22 key: the ordered batch keys, hashed.

    Order matters. The same candidates split differently are a different set of prompts,
    and reusing one split's answer for another would attribute verdicts to a call that
    never happened.
    """
    return content_hash({"batch_prompt_hashes": [str(key) for key in keys]})


def merge_results(
    results: Sequence[ScreenResult], *, model_name: str, prompt_hash: str, snapshot_id: str,
) -> ScreenResult:
    """Fold per-batch answers into the run's single answer.

    A field kept by one batch and rejected by another cannot happen — batches partition
    the candidates — but if it ever did, the rejection wins: the conservative direction
    is to drop a field, never to keep one on the strength of a verdict that was
    contradicted.
    """
    eligible: list[FieldChoice] = []
    rejected: list[FieldRejection] = []
    missing: list[str] = []
    conflicts: list[str] = []
    pairs: list[tuple[str, str]] = []
    ungrounded = 0
    complete = True
    for result in results:
        eligible.extend(result.eligible)
        rejected.extend(result.rejected)
        missing.extend(result.missing_metadata)
        conflicts.extend(result.operator_conflicts)
        pairs.extend(result.paired_vectors)
        ungrounded += int(result.ungrounded_count)
        complete = complete and result.status == STATUS_COMPLETE
    dropped = {item.field_id for item in rejected}
    kept, seen = [], set()
    for choice in eligible:
        if choice.field_id in dropped or choice.field_id in seen:
            continue
        seen.add(choice.field_id)
        kept.append(choice)
    return ScreenResult(
        eligible=tuple(kept), rejected=tuple(rejected),
        missing_metadata=tuple(dict.fromkeys(missing)),
        operator_conflicts=tuple(dict.fromkeys(conflicts)),
        paired_vectors=tuple(dict.fromkeys(pairs)),
        model_name=str(model_name), prompt_hash=str(prompt_hash),
        snapshot_id=str(snapshot_id), ungrounded_count=ungrounded,
        status=STATUS_COMPLETE if complete else STATUS_SKIPPED,
    )


def result_from_row(row: Any, *, candidates: Sequence[DataFieldRecord] = ()) -> ScreenResult:
    """Rebuild a stored result. Dataset/category come from the candidates, not the row.

    The row stores what the model said; the dataset a field belongs to is snapshot fact.
    Keeping them apart means a replayed result cannot quietly acquire metadata the model
    never saw.
    """
    data = dict(row)
    payload = data.get("result_json") or "{}"
    parsed = payload if isinstance(payload, dict) else json.loads(str(payload))
    by_id = {field.field_id: field for field in candidates}

    def _choice(item: Any) -> FieldChoice:
        field_id = str(item.get("field_id"))
        field = by_id.get(field_id)
        return FieldChoice(
            field_id,
            str(item.get("dataset") or (field.dataset if field else "")),
            item.get("category") if field is None else field.category,
            str(item.get("why") or ""),
        )

    return ScreenResult(
        eligible=tuple(_choice(item) for item in parsed.get("eligible", ())),
        rejected=tuple(
            FieldRejection(str(item.get("field_id")), ReasonCode(str(item.get("reason_code"))),
                           str(item.get("why") or ""))
            for item in parsed.get("rejected", ())
        ),
        missing_metadata=tuple(str(item) for item in parsed.get("missing_metadata", ())),
        operator_conflicts=tuple(str(item) for item in parsed.get("operator_conflicts", ())),
        paired_vectors=tuple(
            (str(pair[0]), str(pair[1])) for pair in parsed.get("paired_vectors", ())
            if isinstance(pair, (list, tuple)) and len(pair) == 2
        ),
        model_name=str(data.get("model_name") or parsed.get("model_name") or ""),
        prompt_hash=str(data.get("prompt_hash") or ""),
        snapshot_id=str(parsed.get("snapshot_id") or ""),
        ungrounded_count=int(parsed.get("ungrounded_count") or 0),
        status=str(parsed.get("status") or STATUS_COMPLETE),  # type: ignore[arg-type]
    )


def shortlist(
    results: ScreenResult | Iterable[ScreenResult], *, limit: int | None = None,
) -> tuple[str, ...]:
    """Eligible ids, de-duplicated, in the order the model offered them.

    Accepts one merged result or a sequence of per-batch results, because the funnel holds
    the first and tests often hold the second.
    """
    pool = (results,) if isinstance(results, ScreenResult) else tuple(results)
    seen: set[str] = set()
    ordered: list[str] = []
    for result in pool:
        for choice in result.eligible:
            if choice.field_id in seen:
                continue
            seen.add(choice.field_id)
            ordered.append(choice.field_id)
    return tuple(ordered if limit is None else ordered[: max(0, int(limit))])


__all__ = [
    "CITATION", "PROMPT_TEMPLATE_VERSION", "STATUS_COMPLETE", "STATUS_SKIPPED",
    "SemanticScreener", "batches", "build_prompt", "candidate_material",
    "combined_prompt_hash", "merge_results", "response_schema", "result_from_row",
    "shortlist", "template_hash",
]
