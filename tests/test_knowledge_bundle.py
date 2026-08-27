from datetime import datetime, timezone

from core.worldquant.knowledge_bundle import build_knowledge_bundle


def test_bundle_and_individual_hashes_change_with_content(tmp_path):
    path = tmp_path / "rule.md"
    path.write_text("# One\ntext", encoding="utf-8")
    first = build_knowledge_bundle(tmp_path, expected_files=("rule.md",), ingested_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    path.write_text("# One\nchanged", encoding="utf-8")
    second = build_knowledge_bundle(tmp_path, expected_files=("rule.md",), ingested_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert first.version != second.version
    assert first.files[0].sha256 != second.files[0].sha256
    assert first.files[0].section_titles == ("One",)


def test_missing_expected_file_is_reported_without_crashing(tmp_path):
    bundle = build_knowledge_bundle(tmp_path, expected_files=("missing.md",))
    assert bundle.files[0].status == "MISSING"
    assert bundle.files[0].sha256 is None
