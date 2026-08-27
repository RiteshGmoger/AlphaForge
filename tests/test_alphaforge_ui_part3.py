from generation_two.data_fetcher.smart_search import SmartSearchEngine
from generation_two.gui.alphaforge_ui.fixtures import FixtureReadModelProvider
from generation_two.gui.alphaforge_ui.part3 import (
    PART3_INERT_COMMANDS,
    catalogue_rows,
    compare_candidates,
    validate_preregistration,
)


def test_preregistration_draft_and_frozen_states_are_distinct():
    provider = FixtureReadModelProvider()
    draft = provider.preregistration(state="DRAFT")
    frozen = provider.preregistration(state="PLAN_READY")
    assert draft["status"] == "DRAFT"
    assert draft["test_period_state"] == "DRAFT"
    assert frozen["status"] == "FROZEN"
    assert frozen["test_period_state"] == "FROZEN"
    assert frozen["frozen_timestamp"]
    assert validate_preregistration(frozen) == []


def test_preregistration_client_validation_rejects_invalid_draft():
    draft = FixtureReadModelProvider().preregistration(state="DRAFT")
    draft["allowed_datasets"] = []
    draft["maximum_templates"] = 0
    errors = validate_preregistration(draft)
    assert "At least one allowed dataset is required" in errors
    assert "Maximum templates must be at least 1" in errors


def test_catalogue_uses_real_240_row_cache_and_traces_decisions():
    rows = FixtureReadModelProvider().dataset_catalogue()
    assert len(rows) == 240
    assert all(row["source"].endswith("data_fields_cache_USA_1_TOP3000.json") for row in rows)
    eligible = [row for row in rows if row["decision"] == "ELIGIBLE"]
    rejected = [row for row in rows if row["decision"] == "REJECTED"]
    missing = [row for row in rows if row["decision"] == "MISSING METADATA"]
    assert eligible and rejected and missing
    assert all(row["decision_reason"] for row in eligible + rejected + missing)
    assert any(row["operator_conflict"] for row in rejected)


def test_catalogue_filter_sort_and_search_helpers_are_deterministic():
    provider = FixtureReadModelProvider()
    rows = provider.dataset_catalogue()
    filtered = catalogue_rows(rows, category="Analyst", field_type="MATRIX", decision="ELIGIBLE", sort_by="coverage")
    assert filtered
    assert all(row["category"] == "Analyst" and row["type"] == "MATRIX" and row["decision"] == "ELIGIBLE" for row in filtered)
    assert [row["coverage"] for row in filtered] == sorted(row["coverage"] for row in filtered)
    search = SmartSearchEngine(data_fields={"USA": rows})
    matches = search.search_data_fields("cash flow", "USA", limit=20)
    assert matches
    assert any("cash" in field["description"].lower() for field, score in matches if score > 0)


def test_template_family_and_concrete_candidates_are_not_blurred():
    data = FixtureReadModelProvider().template_lab()
    family = data["families"][0]
    candidates = data["candidates"]
    assert family["dimensions"]
    assert family["expected_candidate_count"] == len(candidates)
    assert all(candidate["parent_family"] == family["family_id"] for candidate in candidates)
    assert all(candidate["expression"] and candidate["candidate_hash"] for candidate in candidates)
    comparison = compare_candidates(candidates, (0, 1))
    assert comparison["status"] == "COMPARING 2 CONCRETE CANDIDATES"


def test_knowledge_screen_data_exposes_six_unresolved_items_and_is_read_only():
    bundle = FixtureReadModelProvider().knowledge_bundle()
    assert bundle["availability"] == "AVAILABLE LOCALLY — INGESTION REQUIRED"
    assert [item["id"] for item in bundle["open_items"]] == [f"OPEN-{number}" for number in range(1, 7)]
    assert all(item["status"] == "UNRESOLVED" for item in bundle["open_items"])
    assert all(source["ingestion_timestamp"] == "NOT INGESTED" for source in bundle["sources"])


def test_all_part3_backend_commands_remain_inert():
    assert {
        "FREEZE_PREREGISTRATION", "GENERATE_TEMPLATES",
        "APPROVE_TEMPLATE_SET", "REJECT_TEMPLATE_SET",
    }.issubset(set(PART3_INERT_COMMANDS.values()))
