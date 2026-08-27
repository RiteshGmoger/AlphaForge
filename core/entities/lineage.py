from .store import EntityStore
def ancestors(store: EntityStore, entity_id: str): return store.lineage(entity_id)
def children(store: EntityStore, entity_id: str): return store.list(parent_id=entity_id)
