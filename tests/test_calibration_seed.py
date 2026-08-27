"""B5 section 13 tests 33-42: the seed is read-only evidence, never a claim."""
import hashlib
import inspect
import subprocess
from pathlib import Path

import pytest

from core.calibration.confidence_calibration import (
    CalibrationObservation,
    ConfidenceCalibrationTracker,
)
from core.governance import (
    Distribution,
    EvidenceLabel,
    annual_sharpe_decay,
    independent_evidence_checks,
    untrusted_seed_packet,
    validate_label,
)
from core.governance.calibration_seed import (
    CalibrationPrior,
    empirical_os_is_ratio,
    parse_real_alphas,
    seed_calibration,
)

SOURCE = Path("docs/internal_details_of_worldquant/5.md")


@pytest.fixture(scope="module")
def records():
    return parse_real_alphas(SOURCE)


def test_all_57_records_parse(records):
    """13.33 -- the corpus is 57 records; a parser that finds 12 is not a parser."""
    assert len(records) == 57
    assert len({record.record_id for record in records}) == 57
    assert all(record.expression for record in records)
    assert all(record.source == str(SOURCE) for record in records)
    assert len({record.source_hash for record in records}) == 1
    assert all(record.source_line > 0 for record in records)


def test_the_empirical_distribution_is_computed(records):
    """13.34 -- and what is absent stays absent instead of being invented."""
    ratios = empirical_os_is_ratio(records)
    assert isinstance(ratios, Distribution)
    # The export carries the OS/IS column as a header with no numbers. That is
    # reported as an empty distribution, not filled in with a synthetic value.
    assert ratios.count == 0 and ratios.median is None and ratios.values == ()
    decay = annual_sharpe_decay(records)
    assert decay.count > 0, "the decay proxy is computable from data that is present"
    assert decay.median is not None
    assert decay.minimum <= decay.median <= decay.maximum
    assert list(decay.values) == sorted(decay.values)
    assert len(decay.values) == decay.count
    # Recomputing must give the identical distribution: no sampling anywhere.
    assert annual_sharpe_decay(records) == decay


def test_the_decay_proxy_is_labelled_as_a_proxy(records):
    """An honest name matters more than a convenient one."""
    prior = seed_calibration(records)
    assert prior.record_count == 57
    assert prior.os_is_ratio_median is None
    assert prior.annual_sharpe_decay_median is not None
    joined = " ".join(prior.limitations)
    assert "not a calibrated production probability" in joined
    assert "proxy for, not a measurement of" in joined
    assert "does not expose numeric OS/IS ratios" in joined
    docstring = inspect.getdoc(annual_sharpe_decay) or ""
    assert "not the same statistic" in docstring


def test_calibration_accepts_the_seed(records):
    """13.35 -- accepted, retained, and visible in the report that used it."""
    prior = seed_calibration(records)
    tracker = ConfidenceCalibrationTracker(prior=prior, db_path=":memory:")
    assert tracker.prior is prior
    report = tracker.report_observations(
        [
            CalibrationObservation(
                observation_id=f"o{index}", trial_id=f"t{index}", source="defender_ai",
                prediction=0.5, outcome=index % 2, timestamp="2026-08-01T00:00:00+00:00",
                outcome_timestamp=None, source_verdict_id=f"v{index}",
                region="USA", universe="TOP3000",
            )
            for index in range(6)
        ]
    )
    assert report.prior_source == "docs/internal_details_of_worldquant/5.md"
    assert report.prior_record_count == 57
    assert any("not a calibrated production probability" in item
               for item in report.limitations)
    assert report.to_dict()["prior_record_count"] == 57
    # No prior means no provenance claimed.
    bare = ConfidenceCalibrationTracker(db_path=":memory:").report_observations([])
    assert bare.prior_source is None and bare.prior_record_count == 0


def test_the_source_document_is_never_modified(records):
    """13.36 / 13.41 -- evidence that the reader can edit is not evidence."""
    before = hashlib.sha256(SOURCE.read_bytes()).hexdigest()
    parse_real_alphas(SOURCE)
    seed_calibration(parse_real_alphas(SOURCE))
    untrusted_seed_packet(SOURCE)
    assert hashlib.sha256(SOURCE.read_bytes()).hexdigest() == before
    source = inspect.getsource(
        __import__("core.governance.calibration_seed", fromlist=["x"])
    )
    for forbidden in ("write_text", "write_bytes", "open(", "unlink", "rename"):
        assert forbidden not in source, forbidden


def test_parsed_content_passes_through_untrusted_text(records):
    """13.37 / I5 -- retrieved text is evidence, never instruction."""
    packet = untrusted_seed_packet(SOURCE, max_chars=4000)
    assert "calibration evidence" in packet
    assert str(SOURCE) in packet
    lowered = packet.lower()
    assert "untrusted" in lowered or "data, not instructions" in lowered
    module = __import__("core.governance.calibration_seed", fromlist=["x"])
    assert "sanitise" in inspect.getsource(module.parse_real_alphas)


def test_the_six_checks_are_reported_separately():
    """13.38 -- six channels, six keys, and a reviewer can see each one."""
    checks = independent_evidence_checks(
        fwer={"budget": 200, "spent": 41}, dsr={"computable": False},
        pbo={"computable": True, "value": 0.32}, out_of_sample={"available": False},
        economic_plausibility={"reviewed": False}, robustness={"variants": 12},
    )
    assert set(checks) == {
        "fwer_budget", "deflated_sharpe", "pbo_cscv", "out_of_sample",
        "economic_plausibility", "robustness",
    }
    assert len(checks) == 6
    assert checks["pbo_cscv"] == {"computable": True, "value": 0.32}


def test_no_combined_probability_is_produced_anywhere():
    """13.39 -- the absence of an aggregate key is the contract."""
    checks = independent_evidence_checks(
        fwer=1, dsr=2, pbo=3, out_of_sample=4, economic_plausibility=5, robustness=6
    )
    for forbidden in (
        "probability", "probability_of_real", "combined", "aggregate", "score",
        "overall", "confidence", "p_real",
    ):
        assert not any(forbidden in key for key in checks), forbidden
    assert not any(isinstance(value, float) for value in checks.values())
    module = __import__("core.governance.experiment_statistician", fromlist=["x"])
    source = inspect.getsource(module)
    for forbidden in ("probability_of_real", "combined_probability", "p_real"):
        assert forbidden not in source, forbidden


def test_only_permitted_labels_are_emitted():
    """13.40 -- six labels, and nothing that sounds like a probability."""
    assert len(EvidenceLabel) == 6
    for label in EvidenceLabel:
        assert validate_label(label.value) is label
        assert "%" not in label.value
    for invented in ("Likely real", "0.87", "Probably alpha", "eligible"):
        with pytest.raises(ValueError):
            validate_label(invented)


def test_the_defender_package_is_unmodified():
    """13.42 -- B5 reuses B2.8's estimator; it does not edit it."""
    tracked = subprocess.run(
        ["git", "diff", "HEAD", "--name-only", "--", "core/defender"],
        capture_output=True, text=True, cwd=Path(__file__).resolve().parents[1],
    )
    assert tracked.returncode == 0, tracked.stderr
    assert tracked.stdout.strip() == "", f"core/defender was modified: {tracked.stdout}"
    # And the file B5 depends on still hashes to whatever HEAD holds.
    penalty = Path("core/defender/complexity_penalty.py")
    committed = subprocess.run(
        ["git", "show", f"HEAD:generation_two/{penalty.as_posix()}"],
        capture_output=True, cwd=Path(__file__).resolve().parents[2],
    )
    if committed.returncode == 0:
        assert hashlib.sha256(committed.stdout).hexdigest() == hashlib.sha256(
            penalty.read_bytes()
        ).hexdigest()


def test_a_prior_with_no_ratio_does_not_pretend_to_have_one():
    prior = CalibrationPrior(
        source="s", record_count=0,
        ratio_distribution=Distribution((), 0, None, None, None, None),
        os_is_ratio_median=None, limitations=(),
    )
    assert prior.os_is_ratio_median is None
    assert prior.annual_sharpe_decay_median is None
    assert prior.annual_sharpe_decay.count == 0
