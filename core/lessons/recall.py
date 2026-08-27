from core.compliance.untrusted_text import wrap
from .ledger import LessonsLedger
def recall_untrusted(ledger:LessonsLedger,*,agent_name:str,max_items:int=20)->str:
    rows=ledger.history(agent_name=agent_name)[-max_items:]
    text='\n'.join(f"[{r.category}/{r.severity}] claimed: {r.what_it_claimed} | truth: {r.what_was_true} | caught by: {r.who_caught_it}" for r in rows)
    return wrap(text,source=f"agent-lessons:{agent_name}",kind="prior-agent-lessons")
