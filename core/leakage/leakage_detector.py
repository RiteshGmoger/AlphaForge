"""Module 2.10: deterministic suspected-leakage evidence detector."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..critic.critic_ai import AgentVerdictEnvelope
from data_fetcher.provenance import DataFieldProvenanceCatalog, DatasetProvenance
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI


POINT_IN_TIME = "POINT_IN_TIME"
SURVIVORSHIP = "SURVIVORSHIP"
DATA_REVISION = "DATA_REVISION"


class LeakageBiasDetector:
    """Flag explicit provenance conflicts without judging alpha validity."""

    def __init__(
        self,
        query_api: MemoryBankQueryAPI,
        writer: MemoryBankWriter,
        provenance: DataFieldProvenanceCatalog,
        *,
        agent_version: str = "2.10.0",
    ) -> None:
        self.query_api = query_api
        self.writer = writer
        self.provenance = provenance
        self.agent_version = agent_version

    def evaluate(self, trial_id: str) -> AgentVerdictEnvelope:
        record = self.query_api.get_by_id(trial_id)
        if record is None:
            raise KeyError(f"no Trial Record with trial_id={trial_id!r}")
        cutoff = _parse_timestamp(record.created_at, "Trial Record created_at")
        if not record.region or not record.datasets_used:
            evidence: tuple[DatasetProvenance, ...] = ()
        else:
            evidence = self.provenance.for_datasets(
                region=record.region, datasets=record.datasets_used
            )

        findings: list[dict[str, Any]] = []
        assessable = [item for item in evidence if item.has_assessable_evidence]
        for item in assessable:
            findings.extend(self._inspect(item, cutoff))

        if findings:
            verdict = "suspected"
            leakage_types = sorted({finding["leakage_type"] for finding in findings})
            reasoning = "Suspected leakage: " + "; ".join(
                finding["reasoning"] for finding in findings
            )
        elif assessable:
            verdict = "no_evidence_of_leakage"
            leakage_types = []
            reasoning = (
                "No explicit provenance conflict was detected in the metadata examined; "
                "this does not prove the research is leakage-free."
            )
        else:
            verdict = "insufficient_evidence"
            leakage_types = []
            reasoning = (
                "Leakage could not be assessed because the available field metadata did "
                "not provide explicit timing, revision, or universe-provenance evidence."
            )

        payload = {
            "leakage_suspected": bool(findings),
            "leakage_types": leakage_types,
            "findings": findings,
            "evidence": [item.to_dict() for item in evidence],
            "trial_cutoff": cutoff.isoformat(),
            "limitations": [
                "Metadata absence is not evidence that a dataset was point-in-time clean.",
                "This advisory detector does not validate expression semantics or vendor history beyond explicit provenance fields.",
            ],
        }
        envelope = AgentVerdictEnvelope(
            agent_name="leakage_bias_detector",
            agent_version=self.agent_version,
            target_trial_id=trial_id,
            verdict=verdict,
            score=0.0,
            confidence=0.0,
            reasoning=reasoning,
            model="deterministic-provenance-rules",
            prompt="trial record plus explicit DataFieldFetcher provenance metadata",
            timestamp=datetime.now(timezone.utc).isoformat(),
            verdict_payload=payload,
        )
        self.writer.log_trial(
            {"leakage_verdict": envelope.to_dict()}, trial_id=trial_id
        )
        return envelope

    @staticmethod
    def _inspect(
        item: DatasetProvenance, cutoff: datetime
    ) -> list[dict[str, Any]]:
        findings: list[dict[str, Any]] = []
        for label, value in (
            ("availability", item.available_at),
            ("effective", item.effective_at),
        ):
            if value is not None and _parse_timestamp(value, label) > cutoff:
                findings.append(
                    _finding(
                        POINT_IN_TIME,
                        item,
                        f"field {item.field_id!r} has {label} timestamp {value} after trial cutoff {cutoff.isoformat()}",
                    )
                )
        if item.point_in_time is False:
            findings.append(
                _finding(
                    POINT_IN_TIME,
                    item,
                    f"field {item.field_id!r} explicitly reports pointInTime=false",
                )
            )
        if item.survivorship_free is False or (
            item.universe_construction is not None
            and item.universe_construction.lower() == "current_constituents"
        ):
            findings.append(
                _finding(
                    SURVIVORSHIP,
                    item,
                    f"field {item.field_id!r} metadata indicates a current/non-survivorship-free universe",
                )
            )
        if item.is_revised is True:
            detail = "with no revision timestamp"
            if item.revised_at is not None:
                revision = _parse_timestamp(item.revised_at, "revision")
                detail = f"at {revision.isoformat()}"
            findings.append(
                _finding(
                    DATA_REVISION,
                    item,
                    f"field {item.field_id!r} explicitly reports revised values {detail}",
                )
            )
        elif item.revised_at is not None and _parse_timestamp(
            item.revised_at, "revision"
        ) > cutoff:
            findings.append(
                _finding(
                    DATA_REVISION,
                    item,
                    f"field {item.field_id!r} has revision timestamp {item.revised_at} after trial cutoff",
                )
            )
        return findings


def _finding(
    leakage_type: str, item: DatasetProvenance, reasoning: str
) -> dict[str, Any]:
    return {
        "leakage_type": leakage_type,
        "dataset": item.dataset,
        "field_id": item.field_id,
        "source_version": item.source_version,
        "reasoning": reasoning,
    }


def _parse_timestamp(value: str, field: str) -> datetime:
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be an ISO-8601 timestamp, got {value!r}") from exc
    if result.tzinfo is None:
        raise ValueError(f"{field} must include a timezone")
    return result.astimezone(timezone.utc)
