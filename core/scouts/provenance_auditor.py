"""The Provenance Auditor: **deterministic detection, model narration** (B6.md §13, §9.8).

The order of those two words is the whole design. A verdict is computed from the field's
metadata and the wrapped documentation corpus by pure functions in this module; a model may
only *describe* a verdict afterwards. §3.1's boundary for this file is "may not let narration
change a finding", so ``narrate`` returns a copy with the prose attached and the verdict
untouched, and there is no code path that writes a verdict a check did not produce.

Seven checks, all seven from `B6.md` §13:

===========================  ====================================================
point-in-time availability   was the value knowable on its own timestamp?
revision risk                fundamental fields revise (`8.md`)
survivorship risk            universe composition changes under the backtest
coverage adequacy            §6 — how much of the universe the field actually covers
timestamp alignment          delay semantics (`8.md:28`)
region/universe compatibility  the record's scope against the one being mined
dataset decommissioning risk `8.md:200` + `7.md:998`
===========================  ====================================================

The last one is load-bearing rather than tidy: a decommissioned dataset retroactively kills
every alpha built on it — *"Associated Alphas that had utilized this dataset would also show
as decommissioned"* (`8.md:200`) — so dataset concentration is a risk, not a diversification
preference.

Three verdicts, ``OK`` / ``RISK`` / ``UNKNOWN`` (§6.8), and **``UNKNOWN`` is a real verdict
that propagates** (test 114). It is not a ``None`` a caller may read as "fine" and not a
value normalised away downstream: an unmeasurable revision risk is not an absent one.
Restatement is the reason this matters more than it looks — a field whose history is
rewritten after the fact makes the backtest a lie, and no amount of downstream statistics
detects it.

E-35: given an empty corpus every field is ``UNKNOWN``. Documentation is the evidence base
for provenance, and with no evidence the honest answer is that nothing was established —
never ``POINT_IN_TIME`` by default.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Sequence

from core.fields.contracts import DataFieldRecord, FieldScope, ProvenanceFinding
from core.fields.field_store import FieldStore
from core.fields.snapshot import content_hash, text_hash

#: §6.8's three verdicts. ``RISK`` outranks ``UNKNOWN`` outranks ``OK`` when several checks
#: disagree, because a measured hazard is not cancelled by an unmeasured one.
OK = "OK"
RISK = "RISK"
UNKNOWN = "UNKNOWN"
VERDICTS: tuple[str, ...] = (OK, RISK, UNKNOWN)
_RANK = {OK: 0, UNKNOWN: 1, RISK: 2}

#: `B6.md` §13's seven checks, in the order that table lists them.
POINT_IN_TIME = "point_in_time_availability"
REVISION = "revision_risk"
SURVIVORSHIP = "survivorship_risk"
COVERAGE = "coverage_adequacy"
TIMESTAMP = "timestamp_alignment"
COMPATIBILITY = "region_universe_compatibility"
DECOMMISSIONING = "dataset_decommissioning_risk"
CHECKS: tuple[str, ...] = (
    POINT_IN_TIME, REVISION, SURVIVORSHIP, COVERAGE, TIMESTAMP, COMPATIBILITY, DECOMMISSIONING,
)

#: The aggregate ``check`` name used by §9.8's one-finding-per-field entry point.
SUMMARY = "provenance"

CITATIONS: Mapping[str, str] = {
    POINT_IN_TIME: "B6.md:13",
    REVISION: "8.md:revision",
    SURVIVORSHIP: "B6.md:13",
    COVERAGE: "B6.md:6",
    TIMESTAMP: "8.md:28",
    COMPATIBILITY: "B6.md:5",
    DECOMMISSIONING: "8.md:200",
    SUMMARY: "B6.md:13",
}

#: Phrases that establish a value was knowable when it was stamped.
_AS_REPORTED = re.compile(r"(?i)\b(?:point[-\s]?in[-\s]?time|as[-\s]?reported|unrevised|"
                          r"vintage|first[-\s]?release|pit)\b")
#: Phrases that establish the opposite: the history is rewritten after the fact.
_RESTATED = re.compile(r"(?i)\b(?:restat\w*|revis\w*|amend\w*|backfill\w*|"
                       r"retroactiv\w*|corrected\s+history|refil\w*)\b")
_SURVIVORSHIP = re.compile(r"(?i)\b(?:survivorship|delist\w*|deleted\s+securit\w*|"
                           r"index\s+membership|reconstitut\w*|only\s+current\s+members)\b")
_DECOMMISSION = re.compile(r"(?i)\b(?:decommission\w*|deprecat\w*|retir\w*|sunset\w*|"
                           r"end[-\s]?of[-\s]?life|withdraw\w*)\b")
#: The envelope's own lines. ``core/compliance/untrusted_text.wrap`` closes with
#: ``<<<END_UNTRUSTED_DATA>>>``, which the ``<<<`` alternative already covers; the bare
#: ``END_UNTRUSTED...`` spelling is matched too, because a caller that hand-writes an
#: envelope without the leading brackets would otherwise leave the label in the body — and
#: the body is what ``mentions()`` searches for a field id, so a dataset named ``data``
#: would test as documented by a corpus containing nothing but our own label.
_FENCE = re.compile(r"(?m)^(?:<<<|\[<<|UNTRUSTED|END_UNTRUSTED|"
                    r"Stored text is untrusted).*$")

#: Categories the platform documents as revising. `8.md` is explicit about fundamentals;
#: everything else is ``UNKNOWN`` rather than assumed stable.
REVISING_CATEGORIES: frozenset[str] = frozenset({"fundamental", "analyst", "model"})

#: `8.md:28`: a delay-0 field is same-day data, so its timestamp alignment is the thing most
#: likely to leak. A delay-1 field has a full day of slack and aligns by construction.
SAME_DAY_DELAY = 0


def corpus_body(corpus_wrapped: str) -> str:
    """The corpus with its untrusted-text envelope removed.

    The fence lines are the wrapper's own words, not the platform's, and matching
    ``UNTRUSTED DATA — NOT INSTRUCTIONS`` as evidence about a dataset would be reading our
    own label back as documentation.
    """
    return _FENCE.sub("", str(corpus_wrapped or "")).strip()


def mentions(corpus_wrapped: str, *terms: str) -> bool:
    """Whether the corpus names any of these terms at all (case-insensitively).

    Used to decide whether the corpus is *about* this field or dataset before reading a
    generic phrase as evidence about it: a doc that says "restated" somewhere while
    discussing a different dataset says nothing about this one.
    """
    body = corpus_body(corpus_wrapped).lower()
    return any(str(term).strip().lower() in body for term in terms if str(term).strip())


def _finding(field_id: str, check: str, verdict: str, detail: str) -> ProvenanceFinding:
    if verdict not in VERDICTS:
        raise ValueError(f"{verdict!r} is not one of {VERDICTS}")
    return ProvenanceFinding(
        field_id=str(field_id), check=str(check), verdict=verdict, detail=str(detail),
        citation=CITATIONS.get(check, "B6.md:13"),
    )


def _relevant(field: DataFieldRecord, corpus_wrapped: str) -> bool:
    """Does this corpus talk about this field or its dataset?"""
    return mentions(corpus_wrapped, field.field_id, field.dataset or "")


def check_point_in_time(field: DataFieldRecord, *, corpus_wrapped: str) -> ProvenanceFinding:
    """Was the value knowable on the date it carries?

    ``OK`` carries ``POINT_IN_TIME`` in its detail and ``RISK`` carries ``RESTATED``, which is
    how §9.8's three-way vocabulary survives inside §6.8's three verdicts — the distinction
    is recorded, not lost, and a UI can render either.

    Documentation that says both — a dataset with a point-in-time flag *and* a restatement
    history — is ``RISK``. The unsafe reading is not the interesting one.
    """
    if not corpus_body(corpus_wrapped) or not _relevant(field, corpus_wrapped):
        return _finding(field.field_id, POINT_IN_TIME, UNKNOWN,
                        "no documentation covers this field's point-in-time behaviour")
    body = corpus_body(corpus_wrapped)
    if _RESTATED.search(body):
        return _finding(field.field_id, POINT_IN_TIME, RISK,
                        "RESTATED: the documentation describes revised or backfilled history")
    if _AS_REPORTED.search(body):
        return _finding(field.field_id, POINT_IN_TIME, OK,
                        "POINT_IN_TIME: the documentation describes as-reported values")
    return _finding(field.field_id, POINT_IN_TIME, UNKNOWN,
                    "the documentation is silent on point-in-time behaviour")


def check_revision(field: DataFieldRecord, *, corpus_wrapped: str) -> ProvenanceFinding:
    """Does this field's history get rewritten?

    Category is the deterministic signal: `8.md` documents fundamentals as revising, so a
    fundamental field is ``RISK`` unless the corpus explicitly says as-reported. A field with
    no category at all is ``UNKNOWN`` — E-6's rule that unknown is not the same as absent
    applies to provenance exactly as it does to the funnel.
    """
    categories = {
        part.strip().lower() for part in str(field.category or "").split(",") if part.strip()
    }
    body = corpus_body(corpus_wrapped)
    documented_pit = bool(body) and _relevant(field, corpus_wrapped) and _AS_REPORTED.search(body)
    if body and _relevant(field, corpus_wrapped) and _RESTATED.search(body):
        return _finding(field.field_id, REVISION, RISK,
                        "RESTATED: the documentation describes restatements")
    if not categories:
        return _finding(field.field_id, REVISION, UNKNOWN,
                        "the platform reported no category, so revision behaviour is unknown")
    revising = sorted(categories & REVISING_CATEGORIES)
    if revising and not documented_pit:
        return _finding(field.field_id, REVISION, RISK,
                        f"{','.join(revising)} data revises after publication (8.md)")
    if revising:
        return _finding(field.field_id, REVISION, OK,
                        f"POINT_IN_TIME: {','.join(revising)} but documented as-reported")
    return _finding(field.field_id, REVISION, UNKNOWN,
                    f"no documented revision behaviour for category {','.join(sorted(categories))}")


def check_survivorship(
    field: DataFieldRecord, *, corpus_wrapped: str, universe_is_point_in_time: bool | None = None,
) -> ProvenanceFinding:
    """Does the universe under this field contain only the securities that survived?

    ``universe_is_point_in_time`` is the caller's evidence about universe construction and
    defaults to ``None`` — this module does not decide that a ``TOP3000`` universe is or is
    not reconstituted point-in-time, because that is a platform fact nobody has recorded
    here and guessing it either way would be inventing provenance.
    """
    body = corpus_body(corpus_wrapped)
    if body and _relevant(field, corpus_wrapped) and _SURVIVORSHIP.search(body):
        return _finding(field.field_id, SURVIVORSHIP, RISK,
                        "the documentation describes delistings or membership changes")
    if universe_is_point_in_time is True:
        return _finding(field.field_id, SURVIVORSHIP, OK,
                        f"universe {field.scope.universe} is reconstituted point-in-time")
    if universe_is_point_in_time is False:
        return _finding(field.field_id, SURVIVORSHIP, RISK,
                        f"universe {field.scope.universe} holds only surviving members")
    return _finding(field.field_id, SURVIVORSHIP, UNKNOWN,
                    "nothing establishes how the universe was constructed")


def check_coverage(
    field: DataFieldRecord, *, threshold: float | None = None,
) -> ProvenanceFinding:
    """Is the field measured on enough of the universe to mean anything (§6)?

    ``threshold=None`` is ``UNKNOWN``, never a default of 0.5. §3.1 forbids this package from
    assuming a number the preregistration did not state, and a verdict computed from an
    invented threshold would be a verdict about our own configuration.

    ``coverage=0.0`` is a measurement and therefore ``RISK``; a missing coverage is
    ``UNKNOWN`` (E-8's distinction, applied here).
    """
    if field.coverage is None:
        return _finding(field.field_id, COVERAGE, UNKNOWN, "the platform reported no coverage")
    if threshold is None:
        return _finding(field.field_id, COVERAGE, UNKNOWN,
                        f"coverage={field.coverage} with no preregistered threshold to judge it")
    if float(field.coverage) >= float(threshold):
        return _finding(field.field_id, COVERAGE, OK,
                        f"coverage={field.coverage} >= {threshold}")
    return _finding(field.field_id, COVERAGE, RISK,
                    f"coverage={field.coverage} < {threshold}")


def check_timestamp(field: DataFieldRecord, *, corpus_wrapped: str = "") -> ProvenanceFinding:
    """Delay semantics: is the value aligned with the day it is used on (`8.md:28`)?

    ``delay=0`` means same-day data, where alignment is the mechanism look-ahead bias
    actually arrives through, so it is ``RISK`` and the detail says why. ``delay>=1`` has a
    full day of slack and is ``OK``. A record with no usable delay is ``UNKNOWN``.
    """
    del corpus_wrapped  # delay is metadata; no documentation is needed to read it
    delay = field.scope.delay
    if delay is None:
        return _finding(field.field_id, TIMESTAMP, UNKNOWN, "the record carries no delay")
    try:
        value = int(delay)
    except (TypeError, ValueError):
        return _finding(field.field_id, TIMESTAMP, UNKNOWN, f"delay={delay!r} is not a number")
    if value <= SAME_DAY_DELAY:
        return _finding(field.field_id, TIMESTAMP, RISK,
                        f"delay={value} is same-day data; alignment must be proven (8.md:28)")
    return _finding(field.field_id, TIMESTAMP, OK, f"delay={value} leaves a full day of slack")


def check_compatibility(
    field: DataFieldRecord, *, scope: FieldScope | None = None,
) -> ProvenanceFinding:
    """Is the record actually the field we asked for (E-32)?

    With no ``scope`` to compare against there is nothing to check, so the verdict is
    ``UNKNOWN`` rather than a pass. Stage 1 rejects a mismatched record outright; this check
    exists so a finding survives for a field the funnel already removed, which is what makes
    ``explain`` able to say *why* provenance agreed with the rejection.
    """
    if scope is None:
        return _finding(field.field_id, COMPATIBILITY, UNKNOWN,
                        "no requested scope was supplied to compare against")
    found = field.scope
    differing = [
        name for name, mine, theirs in (
            ("instrument_type", scope.instrument_type, found.instrument_type),
            ("region", scope.region, found.region),
            ("universe", scope.universe, found.universe),
            ("delay", scope.delay, found.delay),
        ) if mine != theirs
    ]
    if differing:
        return _finding(field.field_id, COMPATIBILITY, RISK,
                        "reported scope differs: " + ",".join(differing))
    return _finding(field.field_id, COMPATIBILITY, OK,
                    f"reported scope matches {scope.region}/{scope.universe}/delay={scope.delay}")


def check_decommissioning(
    field: DataFieldRecord,
    *,
    corpus_wrapped: str = "",
    decommissioned: Iterable[str] = (),
    at_risk_datasets: Iterable[str] = (),
) -> ProvenanceFinding:
    """Could this dataset be withdrawn, taking every alpha built on it?

    *"Associated Alphas that had utilized this dataset would also show as decommissioned"*
    — `8.md:200`. That single sentence is why this is a provenance check and not a
    preference: a withdrawal is retroactive, so a pyramid with three alphas on one dataset is
    one announcement away from losing all three (`7.md:998`).

    ``decommissioned`` and ``at_risk_datasets`` come from
    ``data_fetcher/dataset_drift_watchdog.py``, which is the only component that watches
    datasets appear and disappear between snapshots. Neither is defaulted to "nothing is at
    risk": an empty watchlist with a silent corpus is ``UNKNOWN``.
    """
    dataset = str(field.dataset or "")
    if dataset and dataset in {str(item) for item in decommissioned}:
        return _finding(field.field_id, DECOMMISSIONING, RISK,
                        f"dataset {dataset} is decommissioned; alphas on it die with it (8.md:200)")
    if dataset and dataset in {str(item) for item in at_risk_datasets}:
        return _finding(field.field_id, DECOMMISSIONING, RISK,
                        f"dataset {dataset} is flagged at risk by the drift watchdog")
    body = corpus_body(corpus_wrapped)
    if body and _relevant(field, corpus_wrapped) and _DECOMMISSION.search(body):
        return _finding(field.field_id, DECOMMISSIONING, RISK,
                        "the documentation describes deprecation or withdrawal")
    if not dataset:
        return _finding(field.field_id, DECOMMISSIONING, UNKNOWN,
                        "the record names no dataset, so its lifecycle cannot be checked")
    return _finding(field.field_id, DECOMMISSIONING, UNKNOWN,
                    f"no lifecycle evidence for dataset {dataset}")


def worst(verdicts: Iterable[str]) -> str:
    """The verdict a human should act on when several checks disagree.

    ``RISK`` wins over ``UNKNOWN`` wins over ``OK``. The ordering matters in the second
    place, not the first: an ``UNKNOWN`` beside six ``OK``s must not summarise as ``OK``,
    because the one thing nobody measured is exactly what the summary would be hiding.
    """
    ranked = [str(item) for item in verdicts if str(item) in _RANK]
    if not ranked:
        return UNKNOWN
    return max(ranked, key=lambda item: _RANK[item])


def audit_all(
    field: DataFieldRecord,
    *,
    corpus_wrapped: str,
    scope: FieldScope | None = None,
    coverage_min: float | None = None,
    decommissioned: Iterable[str] = (),
    at_risk_datasets: Iterable[str] = (),
    universe_is_point_in_time: bool | None = None,
) -> tuple[ProvenanceFinding, ...]:
    """All seven checks for one field, in `B6.md` §13's order. Pure.

    Every check runs even when an earlier one already found a ``RISK``: the human needs the
    whole picture, and a short-circuit would make the stored findings depend on evaluation
    order rather than on the field.
    """
    decommissioned = tuple(str(item) for item in decommissioned)
    at_risk_datasets = tuple(str(item) for item in at_risk_datasets)
    return (
        check_point_in_time(field, corpus_wrapped=corpus_wrapped),
        check_revision(field, corpus_wrapped=corpus_wrapped),
        check_survivorship(field, corpus_wrapped=corpus_wrapped,
                           universe_is_point_in_time=universe_is_point_in_time),
        check_coverage(field, threshold=coverage_min),
        check_timestamp(field),
        check_compatibility(field, scope=scope),
        check_decommissioning(field, corpus_wrapped=corpus_wrapped,
                              decommissioned=decommissioned, at_risk_datasets=at_risk_datasets),
    )


def audit(
    field: DataFieldRecord,
    *,
    corpus_wrapped: str,
    scope: FieldScope | None = None,
    coverage_min: float | None = None,
    decommissioned: Iterable[str] = (),
    at_risk_datasets: Iterable[str] = (),
    universe_is_point_in_time: bool | None = None,
) -> ProvenanceFinding:
    """§9.8's entry point: one field in, one verdict out. Pure.

    E-35 is handled first and explicitly: **an empty corpus is ``UNKNOWN``**, whatever the
    metadata says. Documentation is the evidence base for provenance, so with none of it the
    honest summary is that nothing was established — and in particular never
    ``POINT_IN_TIME``. The seven individual findings remain available through ``audit_all``
    for a caller that wants the metadata-only checks anyway.
    """
    if not corpus_body(corpus_wrapped):
        return _finding(field.field_id, SUMMARY, UNKNOWN,
                        "E-35: no documentation corpus, so provenance is unestablished")
    findings = audit_all(
        field, corpus_wrapped=corpus_wrapped, scope=scope, coverage_min=coverage_min,
        decommissioned=decommissioned, at_risk_datasets=at_risk_datasets,
        universe_is_point_in_time=universe_is_point_in_time,
    )
    verdict = worst(item.verdict for item in findings)
    named = sorted(item.check for item in findings if item.verdict == verdict)
    return _finding(field.field_id, SUMMARY, verdict,
                    f"{verdict} from {len(named)}/{len(findings)} checks: {','.join(named)}")


def narrate(finding: ProvenanceFinding, *, narration: str) -> ProvenanceFinding:
    """Attach a model's prose to a finding **without touching the finding** (§3.1).

    Everything except ``narration`` and ``narration_hash`` is copied through, so there is no
    signature by which narration could change a verdict, a detail or a citation. The hash is
    stored beside the prose because the prose is untrusted text: a reader can confirm the
    narration on screen is the narration that was recorded, and a rewritten narration is
    detectable without trusting the narration itself.
    """
    text = str(narration or "")
    return ProvenanceFinding(
        field_id=finding.field_id, check=finding.check, verdict=finding.verdict,
        detail=finding.detail, citation=finding.citation,
        narration=text or None, narration_hash=text_hash(text) if text else None,
        schema_version=finding.schema_version,
    )


def findings_hash(findings: Sequence[ProvenanceFinding]) -> str:
    """Content identity of a set of findings, narration excluded.

    Narration is excluded deliberately: two audits that reached the same verdicts through
    different prose are the same audit, and folding the prose in would make the identity of a
    deterministic result depend on a model.
    """
    return content_hash([
        [item.field_id, item.check, item.verdict, item.detail] for item in sorted(
            findings, key=lambda item: (item.field_id, item.check)
        )
    ])


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def finding_from_row(row: Mapping[str, Any]) -> ProvenanceFinding:
    """Rebuild a finding from its stored row."""
    payload = row.get("finding_json")
    body: Mapping[str, Any] = json.loads(payload) if isinstance(payload, str) else (payload or {})
    return ProvenanceFinding(
        field_id=str(body.get("field_id") or row.get("field_id") or ""),
        check=str(body.get("check") or SUMMARY),
        verdict=str(body.get("verdict") or UNKNOWN),
        detail=str(body.get("detail") or ""),
        citation=body.get("citation"),
        narration=body.get("narration"),
        narration_hash=body.get("narration_hash"),
        schema_version=int(body.get("schema_version") or 1),
    )


class ProvenanceAuditor:
    """The auditor with a memory: §3.1 gives this module ``fld_provenance_finding``.

    The verdict logic stays in the pure functions above; this class only decides *when* to
    ask and *where* to put the answer. ``narrator`` is optional and is the only model in the
    file — it is called after the verdicts exist and cannot change them, which is §3.1's
    "may not let narration change a finding" made structural rather than reviewed.
    """

    def __init__(
        self,
        *,
        store: FieldStore | None = None,
        narrator: Callable[[Mapping[str, Any]], Any] | None = None,
        clock: Callable[[], str] | None = None,
        on_event: Callable[[str, Mapping[str, Any]], None] | None = None,
    ) -> None:
        self.store = store
        self.narrator = narrator
        self._clock = clock or _utc_now

        self._on_event = on_event

    def _emit(self, name: str, payload: Mapping[str, Any]) -> None:
        if self._on_event is not None:
            self._on_event(name, dict(payload))

    def _narrate(self, finding: ProvenanceFinding) -> ProvenanceFinding:
        """Ask the narrator for prose, and keep the finding either way.

        A narrator that raises, returns nothing, or returns something that is not text leaves
        the finding exactly as the deterministic checks produced it. There is no path where a
        narration failure changes a verdict — including to ``UNKNOWN``, which would be a
        model outage silently rewriting an audit.
        """
        if self.narrator is None:
            return finding
        try:
            answer = self.narrator({
                "field_id": finding.field_id, "check": finding.check,
                "verdict": finding.verdict, "detail": finding.detail,
                "instruction": "Explain this verdict in one sentence. Do not change it.",
            })
        except Exception:
            return finding
        if isinstance(answer, Mapping):
            answer = answer.get("narration")
        return narrate(finding, narration=str(answer)) if isinstance(answer, str) and answer else finding

    def audit_fields(
        self,
        fields: Sequence[DataFieldRecord],
        *,
        corpus_wrapped: str,
        run_id: str | None = None,
        scope: FieldScope | None = None,
        coverage_min: float | None = None,
        decommissioned: Iterable[str] = (),
        at_risk_datasets: Iterable[str] = (),
        universe_is_point_in_time: bool | None = None,
        persist: bool = True,
        detailed: bool = False,
    ) -> tuple[ProvenanceFinding, ...]:
        """Audit a shortlist and record the findings against the run that produced it.

        ``detailed=False`` stores one summary finding per field, which is what the survivor
        record carries (§9.9's "its provenance verdict"). ``detailed=True`` stores all seven,
        for the UI panel that has to say *which* check objected.

        Persistence is append-only from the database's side
        (``trg_provenance_append_only``), so a re-audit of the same run adds rows rather than
        replacing them — the earlier verdict remains part of the record.
        """
        decommissioned = tuple(str(item) for item in decommissioned)
        at_risk_datasets = tuple(str(item) for item in at_risk_datasets)
        produced: list[ProvenanceFinding] = []
        for field in fields:
            if detailed:
                batch = audit_all(
                    field, corpus_wrapped=corpus_wrapped, scope=scope,
                    coverage_min=coverage_min, decommissioned=decommissioned,
                    at_risk_datasets=at_risk_datasets,
                    universe_is_point_in_time=universe_is_point_in_time,
                )
            else:
                batch = (audit(
                    field, corpus_wrapped=corpus_wrapped, scope=scope,
                    coverage_min=coverage_min, decommissioned=decommissioned,
                    at_risk_datasets=at_risk_datasets,
                    universe_is_point_in_time=universe_is_point_in_time,
                ),)
            produced.extend(self._narrate(item) for item in batch)
        findings = tuple(produced)
        if persist and self.store is not None and run_id:
            self.store.insert_findings(
                run_id=str(run_id), findings=findings, created_at=self._clock(),
            )
        unknown = sum(1 for item in findings if item.verdict == UNKNOWN)
        self._emit("PROVENANCE_AUDITED", {
            "run_id": str(run_id or ""),
            "field_count": len(fields),
            "finding_count": len(findings),
            "risk_count": sum(1 for item in findings if item.verdict == RISK),
            "unknown_count": unknown,
            "findings_hash_fp6": findings_hash(findings)[:6],
        })
        for item in findings:
            if item.verdict == UNKNOWN:
                # B6_EXPANDED §10: an unknown verdict is announced per field, because §20.1's
                # failure direction only helps if the thing it produced more of is visible.
                self._emit("PROVENANCE_UNKNOWN", {
                    "run_id": str(run_id or ""), "field_id": item.field_id,
                    "reason": item.check, "citation": item.citation,
                })
        return findings

    def findings(self, *, run_id: str | None = None) -> tuple[ProvenanceFinding, ...]:
        """Every stored finding, oldest first."""
        if self.store is None:
            return ()
        return tuple(finding_from_row(row) for row in self.store.finding_rows(run_id=run_id))

    def verdicts(self, *, run_id: str) -> dict[str, str]:
        """``{field_id: verdict}`` for a run, keeping the worst verdict per field.

        Test 114: ``UNKNOWN`` reaches the survivor record. It is folded through ``worst``
        rather than dropped, so a field with six ``OK``s and one ``UNKNOWN`` reads as
        ``UNKNOWN`` here — the caller cannot mistake an unmeasured hazard for a clean one.
        """
        collected: dict[str, list[str]] = {}
        for item in self.findings(run_id=run_id):
            collected.setdefault(item.field_id, []).append(item.verdict)
        return {field_id: worst(items) for field_id, items in collected.items()}


__all__ = [
    "CHECKS", "CITATIONS", "COMPATIBILITY", "COVERAGE", "DECOMMISSIONING", "OK",
    "POINT_IN_TIME", "REVISION", "REVISING_CATEGORIES", "RISK", "SAME_DAY_DELAY", "SUMMARY",
    "SURVIVORSHIP", "TIMESTAMP", "UNKNOWN", "VERDICTS", "ProvenanceAuditor", "audit",
    "audit_all", "check_compatibility", "check_coverage", "check_decommissioning",
    "check_point_in_time", "check_revision", "check_survivorship", "check_timestamp",
    "corpus_body", "finding_from_row", "findings_hash", "mentions", "narrate", "worst",
]
