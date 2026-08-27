from pathlib import Path
import sqlite3

from core.critic import CriticAI
from core.mining.duplicate_detector import MiningDuplicateDetector
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from rule_book.ingestion import ParsedRule
from rule_book.rule_engine import RuleBook
from storage.trial_record_storage import TrialRecordStorage


def test_mixed_batch_uses_real_detector_rule_engine_and_memory_apis(tmp_path: Path) -> None:
    storage = TrialRecordStorage(tmp_path / "trials.db")
    writer = MemoryBankWriter(storage=storage)
    query = MemoryBankQueryAPI(storage=storage)
    detector_db = tmp_path / "duplicates.db"
    with sqlite3.connect(detector_db) as conn:
        conn.execute("CREATE TABLE backtest_results (template TEXT, region TEXT, success INTEGER)")
        conn.execute("CREATE TABLE generated_templates (template_hash TEXT)")
    detector = MiningDuplicateDetector(db_path=str(detector_db))
    book = RuleBook()
    book.ingest_parsed_rules([ParsedRule("r1", "expression must not contain forbidden", "rules.md", "1", "2026-01-01T00:00:00+00:00")])
    book.classify_rule("r1", "hard")
    book.attach_checker("r1", lambda c: "forbidden" not in c)
    critic = CriticAI(detector, writer)

    expressions = ["close", "rank(close)", "rank(close)", "forbidden + close", "rank(volume)"]
    verdicts = []
    for index, expression in enumerate(expressions):
        trial_id = writer.log_trial({"expression_text": expression})
        verdicts.append(critic.evaluate(expression, book.check_candidate(expression), target_trial_id=trial_id))
        if index == 1:
            with sqlite3.connect(detector_db) as conn:
                conn.execute("INSERT INTO backtest_results(template, region, success) VALUES (?, ?, ?)", (expression, None, 1))

    assert [v.verdict for v in verdicts] == ["fail", "pass", "fail", "fail", "pass"]
    assert query.get_by_id(verdicts[0].target_trial_id).critic_verdict["agent_name"] == "critic_ai"
