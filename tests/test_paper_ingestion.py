from datetime import datetime, timezone
from pathlib import Path

from reportlab.pdfgen import canvas

from core.papers import PaperIngestor

NOW = datetime(2026, 8, 21, tzinfo=timezone.utc)


def make_pdf(path: Path) -> None:
    doc = canvas.Canvas(str(path))
    doc.setTitle("Momentum and Value Factors")
    doc.drawString(72, 760, "Momentum and Value Factors")
    doc.drawString(72, 730, "We find that twelve-month momentum predicts cross-sectional equity returns.")
    doc.drawString(72, 710, "The value premium is associated with expected returns after controlling for market risk.")
    doc.drawString(72, 690, "This paper does not evaluate a production trading strategy.")
    doc.save()


def test_ingest_known_pdf_extracts_topically_faithful_seeds(tmp_path):
    path = tmp_path / "factor_paper.pdf"
    make_pdf(path)
    result = PaperIngestor().ingest_file(path, extracted_at=NOW)
    assert result.status == "INGESTED"
    assert result.document.title == "Momentum and Value Factors"
    assert result.document.page_count == 1
    assert result.seeds
    text = " ".join(seed.seed_text.lower() for seed in result.seeds)
    assert "momentum" in text and "predicts" in text
    assert "value" in text and "expected returns" in text
    assert all(seed.paraphrase_status == "EXTRACTED_VERBATIM" for seed in result.seeds)
    assert all(seed.evaluation_status == "NOT_EVALUATED" for seed in result.seeds)
    assert all(seed.provenance.startswith("paper:") for seed in result.seeds)


def test_text_ingestion_is_deterministic_for_fixed_clock():
    text = "Momentum predicts returns across stocks. Value is associated with a premium."
    first = PaperIngestor().ingest_text(text, source_path="paper.txt", extracted_at=NOW)
    second = PaperIngestor().ingest_text(text, source_path="paper.txt", extracted_at=NOW)
    assert first.to_dict() == second.to_dict()


def test_no_topical_claims_means_explicit_no_seed():
    result = PaperIngestor().ingest_text("A general introduction to this document.", extracted_at=NOW)
    assert result.status == "INGESTED_NO_SEEDS"
    assert not result.seeds
    assert result.warnings


def test_missing_file_is_explicit_failure(tmp_path):
    result = PaperIngestor().ingest_file(tmp_path / "missing.pdf")
    assert result.status == "FAILED"
    assert result.errors


def test_seed_does_not_evaluate_or_generate_expression():
    result = PaperIngestor().ingest_text("Liquidity predicts returns in the cross-section.", extracted_at=NOW)
    seed = result.seeds[0]
    assert seed.evaluation_status == "NOT_EVALUATED"
    assert "alpha" not in seed.to_dict()


def test_seed_has_explicit_researcher_2_11_adapter():
    seed = PaperIngestor().ingest_text("Liquidity predicts returns in the cross-section.", extracted_at=NOW).seeds[0]
    packet = seed.to_researcher_input()
    assert packet["hypothesis_text"] == seed.seed_text
    assert packet["evaluation_status"] == "NOT_EVALUATED"
    assert packet["source"] == seed.provenance
