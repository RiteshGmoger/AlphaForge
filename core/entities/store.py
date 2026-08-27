"""SQLite B4 entity store with relational ownership and immutability."""
from __future__ import annotations
import json, sqlite3
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from .models import *
from core.contracts.states import can_transition
IMMUTABLE={"HypothesisVersion","EvidencePacket","AuditEvent","GateDecision"}
PARENT_TYPES={"Hypothesis":"ResearchProgram","HypothesisVersion":"Hypothesis","Preregistration":"HypothesisVersion","ExperimentRound":"HypothesisVersion","TemplateFamily":"ExperimentRound","TemplateCandidate":"TemplateFamily","SimulationBatch":"TemplateCandidate","SimulationJob":"SimulationBatch","EvidencePacket":"SimulationJob","ModelReview":"EvidencePacket","GateDecision":"EvidencePacket","SubmissionCandidate":"GateDecision"}

class EntityStore:
    def __init__(self,db_path):
        self.db_path=str(db_path); Path(self.db_path).parent.mkdir(parents=True,exist_ok=True)
        c=self._connect(); self._migrate(c); c.close()
    def _connect(self):
        c=sqlite3.connect(self.db_path,timeout=30,isolation_level=None); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON'); c.execute('PRAGMA busy_timeout=30000'); return c
    @contextmanager
    def transaction(self):
        c=self._connect()
        try: c.execute('BEGIN IMMEDIATE'); yield c; c.commit()
        except Exception: c.rollback(); raise
        finally: c.close()
    def _migrate(self,c):
        c.execute('PRAGMA journal_mode=WAL')
        c.executescript("""CREATE TABLE IF NOT EXISTS entities(entity_id TEXT PRIMARY KEY,entity_type TEXT NOT NULL,parent_id TEXT,version INTEGER NOT NULL,created_at TEXT NOT NULL,config_hash TEXT NOT NULL,rule_bundle_hash TEXT NOT NULL,model_identity TEXT,status TEXT NOT NULL,payload_json TEXT NOT NULL);CREATE INDEX IF NOT EXISTS idx_entities_parent ON entities(parent_id);CREATE INDEX IF NOT EXISTS idx_entities_type ON entities(entity_type);CREATE TABLE IF NOT EXISTS entity_relationships(child_id TEXT PRIMARY KEY REFERENCES entities(entity_id) ON DELETE CASCADE,parent_id TEXT NOT NULL REFERENCES entities(entity_id) ON DELETE RESTRICT);CREATE INDEX IF NOT EXISTS idx_entity_relationships_parent ON entity_relationships(parent_id);CREATE TRIGGER IF NOT EXISTS trg_entity_relationship_insert AFTER INSERT ON entities WHEN NEW.parent_id IS NOT NULL BEGIN INSERT INTO entity_relationships(child_id,parent_id) VALUES(NEW.entity_id,NEW.parent_id); END;CREATE TRIGGER IF NOT EXISTS trg_entity_parent_immutable BEFORE UPDATE OF parent_id ON entities WHEN NEW.parent_id IS NOT OLD.parent_id BEGIN SELECT RAISE(ABORT,'entity parent is immutable'); END;CREATE TRIGGER IF NOT EXISTS trg_entity_parent_delete BEFORE DELETE ON entities WHEN EXISTS (SELECT 1 FROM entity_relationships WHERE parent_id=OLD.entity_id) BEGIN SELECT RAISE(ABORT,'entity has children'); END;""")
        orphan=c.execute("SELECT child.entity_id,child.parent_id FROM entities child LEFT JOIN entities parent ON parent.entity_id=child.parent_id WHERE child.parent_id IS NOT NULL AND parent.entity_id IS NULL LIMIT 1").fetchone()
        if orphan is not None: raise RuntimeError(f"entity migration found orphaned parent reference: {orphan['entity_id']} -> {orphan['parent_id']}")
        c.execute("INSERT OR IGNORE INTO entity_relationships(child_id,parent_id) SELECT entity_id,parent_id FROM entities WHERE parent_id IS NOT NULL")
        for typ in IMMUTABLE:
            c.execute(f"CREATE TRIGGER IF NOT EXISTS trg_{typ.lower()}_immutable BEFORE UPDATE ON entities WHEN OLD.entity_type='{typ}' BEGIN SELECT RAISE(ABORT,'immutable entity'); END")
        c.execute("CREATE TRIGGER IF NOT EXISTS trg_auditevent_delete BEFORE DELETE ON entities WHEN OLD.entity_type='AuditEvent' BEGIN SELECT RAISE(ABORT,'audit event is append-only'); END")
        c.execute("CREATE TRIGGER IF NOT EXISTS trg_preregistration_frozen BEFORE UPDATE ON entities WHEN OLD.entity_type='Preregistration' AND OLD.status='FROZEN' BEGIN SELECT RAISE(ABORT,'frozen preregistration'); END")
        c.commit()
    def _validate_parent(self,entity,c=None):
        expected=PARENT_TYPES.get(entity.__class__.__name__)
        if expected and entity.parent_id is None: raise ValueError(f'{entity.__class__.__name__} requires parent_id')
        if expected:
            parent=(self._get_in(c,entity.parent_id) if c is not None else self.get(entity.parent_id))
            if parent is None: raise ValueError(f'parent entity does not exist: {entity.parent_id}')
            if parent.__class__.__name__ != expected: raise ValueError(f'{entity.__class__.__name__} requires parent type {expected}')
        fields={'HypothesisVersion':'hypothesis_id','Preregistration':'hypothesis_version_id','ExperimentRound':'hypothesis_version_id','TemplateFamily':'experiment_round_id','TemplateCandidate':'family_id','SimulationJob':'batch_id','EvidencePacket':'simulation_job_id','ModelReview':'evidence_packet_id','GateDecision':'evidence_packet_id','SubmissionCandidate':'gate_decision_id'}
        field=fields.get(entity.__class__.__name__)
        if field and getattr(entity,field) != entity.parent_id: raise ValueError(f'{field} must match parent_id')
    def _save(self,c,entity):
        typ=entity.__class__.__name__
        if typ not in ENTITY_BY_NAME: raise TypeError(f'unsupported entity {typ}')
        payload=asdict(entity)
        if entity.config_hash == 'UNKNOWN' or entity.rule_bundle_hash == 'UNKNOWN':
            raise ValueError('real entities require config_hash and rule_bundle_hash')
        self._validate_parent(entity,c)
        c.execute('INSERT INTO entities VALUES(?,?,?,?,?,?,?,?,?,?)',(entity.entity_id,typ,entity.parent_id,entity.version,entity.created_at,entity.config_hash,entity.rule_bundle_hash,entity.model_identity,entity.status,json.dumps(payload,sort_keys=True)))
        return entity.entity_id
    def save(self,entity):
        with self.transaction() as c: return self._save(c,entity)
    def save_all(self,entities):
        with self.transaction() as c: return tuple(self._save(c,entity) for entity in entities)
    def get(self,entity_id,cls=None):
        c=self._connect(); row=c.execute('SELECT * FROM entities WHERE entity_id=?',(entity_id,)).fetchone(); c.close()
        if row is None:return None
        target=cls or ENTITY_BY_NAME[row['entity_type']]; return target(**json.loads(row['payload_json']))
    def list(self,cls=None,*,parent_id=None):
        c=self._connect(); sql='SELECT entity_id FROM entities'; cond=[]; args=[]
        if cls:cond.append('entity_type=?');args.append(cls.__name__)
        if parent_id is not None:cond.append('parent_id=?');args.append(parent_id)
        if cond:sql+=' WHERE '+' AND '.join(cond)
        sql+=' ORDER BY created_at,entity_id'; rows=c.execute(sql,args).fetchall();c.close();return [self.get(r['entity_id']) for r in rows]
    def update_payload(self,entity_id,changes):
        with self.transaction() as c:
            current=self._get_in(c,entity_id)
            if current is None:raise KeyError(entity_id)
            data=asdict(current);data.update(changes);replacement=current.__class__(**data)
            self._validate_parent(replacement,c)
            cursor=c.execute('UPDATE entities SET status=?,payload_json=? WHERE entity_id=?',(replacement.status,json.dumps(asdict(replacement),sort_keys=True),entity_id))
            if cursor.rowcount != 1: raise RuntimeError(f'entity update lost compare-and-swap for {entity_id}')
            return replacement
    def _get_in(self,c,entity_id,cls=None):
        row=c.execute('SELECT * FROM entities WHERE entity_id=?',(entity_id,)).fetchone()
        if row is None:return None
        target=cls or ENTITY_BY_NAME[row['entity_type']]; return target(**json.loads(row['payload_json']))
    def freeze_preregistration(self,entity_id):
        with self.transaction() as c:
            current=self._get_in(c,entity_id,Preregistration)
            if current is None:raise KeyError(entity_id)
            if current.state!='DRAFT':raise ValueError('only a draft preregistration can freeze')
            data=asdict(current);data.update(state='FROZEN',status='FROZEN',frozen_at=now_iso())
            cursor=c.execute('UPDATE entities SET status=?,payload_json=? WHERE entity_id=? AND entity_type=\'Preregistration\' AND status=\'DRAFT\'',('FROZEN',json.dumps(data,sort_keys=True),entity_id))
            if cursor.rowcount != 1: raise RuntimeError('preregistration freeze lost compare-and-swap')
            return Preregistration(**data)
    def transition_hypothesis(self,entity_id,to_state):
        current=self.get(entity_id,Hypothesis)
        if current is None:raise KeyError(entity_id)
        if not can_transition('hypothesis',current.status,to_state):raise ValueError(f'illegal hypothesis transition {current.status} -> {to_state}')
        changes={'status':to_state}
        if to_state=='PAUSED': changes['previous_active_state']=current.status
        return self.update_payload(entity_id,changes)
    def resume_hypothesis(self,entity_id):
        current=self.get(entity_id,Hypothesis)
        if current is None:raise KeyError(entity_id)
        if current.status!='PAUSED' or not current.previous_active_state:raise ValueError('hypothesis is not resumable')
        if not can_transition('hypothesis','PAUSED',current.previous_active_state):raise ValueError('stored resume state is not legal')
        return self.update_payload(entity_id,{'status':current.previous_active_state,'previous_active_state':None})
    def revive(self,hypothesis_id,*,reason,budget_allocation):
        if not reason.strip() or budget_allocation<=0:raise ValueError('revival requires reason and fresh positive budget')
        with self.transaction() as c:
            hypothesis=self._get_in(c,hypothesis_id,Hypothesis)
            if hypothesis is None:raise KeyError(hypothesis_id)
            if hypothesis.status!='KILLED':raise ValueError('only a killed hypothesis can be revived')
            versions=[self._get_in(c,row.entity_id) for row in self._list_ids(c,HypothesisVersion,hypothesis_id)]
            prior=max(versions,key=lambda x:x.version) if versions else None
            revived=HypothesisVersion(parent_id=hypothesis_id,hypothesis_id=hypothesis_id,hypothesis_text=prior.hypothesis_text if prior else hypothesis.hypothesis_text,authored_by=hypothesis.authored_by,derived_from_version_id=prior.entity_id if prior else None,change_reason=reason,budget_allocation=budget_allocation,version=(prior.version+1 if prior else 1),config_hash=hypothesis.config_hash,rule_bundle_hash=hypothesis.rule_bundle_hash)
            self._save(c,revived)
            return revived
    def _list_ids(self,c,cls,parent_id):
        return [type('Row',(),{'entity_id':row['entity_id']}) for row in c.execute('SELECT entity_id FROM entities WHERE entity_type=? AND parent_id=? ORDER BY created_at,entity_id',(cls.__name__,parent_id)).fetchall()]
    def lineage(self,entity_id):
        out=[];current=self.get(entity_id)
        while current is not None:
            out.append(current);current=self.get(current.parent_id) if current.parent_id else None
        return out

    def control_tower_dto(self):
        from core.contracts.dtos import ControlTowerDTO,Provenance
        programs=self.list(ResearchProgram);hypotheses=self.list(Hypothesis)
        return ControlTowerDTO(programs=[x.to_dict() for x in programs],active_hypotheses=[x.to_dict() for x in hypotheses if x.status not in {'KILLED','FAILED'}],recent_learning=[],mock_marker='',provenance_block=Provenance(entity_id='control-tower',config_hash='MULTIPLE',rule_bundle_hash='MULTIPLE',status='LIVE'))
    def workspace_dto(self,hypothesis_id):
        from core.contracts.dtos import HypothesisWorkspaceDTO,Provenance
        h=self.get(hypothesis_id,Hypothesis)
        if h is None:raise KeyError(hypothesis_id)
        versions=self.list(HypothesisVersion,parent_id=hypothesis_id);v=max(versions,key=lambda x:x.version) if versions else None
        preregs=self.list(Preregistration,parent_id=v.entity_id) if v else []
        return HypothesisWorkspaceDTO(hypothesis=h.to_dict(),version=v.to_dict() if v else {},lifecycle={'state':h.status,'previous_active_state':h.previous_active_state},preregistration=preregs[-1].to_dict() if preregs else {},mock_marker='',provenance_block=Provenance(entity_id=h.entity_id,parent_id=h.parent_id,version=h.version,created_at=h.created_at,config_hash=h.config_hash,rule_bundle_hash=h.rule_bundle_hash,status=h.status))
