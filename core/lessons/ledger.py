"""Append-only ledger for mistakes proved by deterministic evidence."""
from __future__ import annotations
import sqlite3
from dataclasses import dataclass
from datetime import datetime,timezone
from pathlib import Path
from uuid import uuid4
from .categories import CATEGORIES

def now_iso():return datetime.now(timezone.utc).isoformat()
@dataclass(frozen=True)
class AgentMistake:
    mistake_id:str;agent_name:str;agent_version:str;model_identity:str|None;provider:str|None;evidence_packet_hash:str|None;what_it_claimed:str;what_was_true:str;who_caught_it:str;category:str;severity:str;prompt_config_version:str|None;detected_at:str
class LessonsLedger:
    def __init__(self,db_path):
        self.db_path=str(db_path);Path(self.db_path).parent.mkdir(parents=True,exist_ok=True);c=self._connect();self._migrate(c);c.close()
    def _connect(self):
        c=sqlite3.connect(self.db_path,timeout=30,isolation_level=None)
        c.row_factory=sqlite3.Row
        c.execute('PRAGMA journal_mode=WAL')
        c.execute('PRAGMA synchronous=NORMAL')
        c.execute('PRAGMA busy_timeout=30000')
        return c
    def _migrate(self,c):
        cats=','.join(repr(x) for x in CATEGORIES)
        c.executescript(f"""CREATE TABLE IF NOT EXISTS agent_mistakes(mistake_id TEXT PRIMARY KEY,agent_name TEXT NOT NULL,agent_version TEXT NOT NULL,model_identity TEXT,provider TEXT,evidence_packet_hash TEXT,what_it_claimed TEXT NOT NULL,what_was_true TEXT NOT NULL,who_caught_it TEXT NOT NULL,category TEXT NOT NULL CHECK(category IN ({cats})),severity TEXT NOT NULL,prompt_config_version TEXT,detected_at TEXT NOT NULL);CREATE INDEX IF NOT EXISTS idx_mistakes_agent ON agent_mistakes(agent_name,detected_at);CREATE INDEX IF NOT EXISTS idx_mistakes_cat ON agent_mistakes(category);CREATE TRIGGER IF NOT EXISTS trg_agent_mistakes_update BEFORE UPDATE ON agent_mistakes BEGIN SELECT RAISE(ABORT,'agent mistakes are append-only');END;CREATE TRIGGER IF NOT EXISTS trg_agent_mistakes_delete BEFORE DELETE ON agent_mistakes BEGIN SELECT RAISE(ABORT,'agent mistakes are append-only');END;""");c.commit()
    def record(self,*,deterministic_evidence:bool,disagreement_source:str="deterministic",mistake_id=None,detected_at=None,**fields):
        if not deterministic_evidence or disagreement_source!='deterministic':return None
        item=AgentMistake(mistake_id or uuid4().hex,detected_at=detected_at or now_iso(),**fields)
        c=self._connect()
        try:
            c.execute('BEGIN IMMEDIATE')
            c.execute('INSERT INTO agent_mistakes VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',tuple(item.__dict__.values()))
            c.commit()
        except Exception:
            c.rollback(); raise
        finally:
            c.close()
        return item.mistake_id
    def record_mistake(self, **fields):
        return self.record(**fields)
    def query(self, *, agent_name=None, category=None):
        return self.history(agent_name=agent_name, category=category)
    def history(self,*,agent_name=None,category=None):
        c=self._connect();sql='SELECT * FROM agent_mistakes';args=[];cond=[]
        if agent_name:cond.append('agent_name=?');args.append(agent_name)
        if category:cond.append('category=?');args.append(category)
        if cond:sql+=' WHERE '+' AND '.join(cond)
        sql+=' ORDER BY detected_at,mistake_id';rows=c.execute(sql,args).fetchall();c.close();return [AgentMistake(**dict(r)) for r in rows]

AgentMistakeLedger = LessonsLedger
