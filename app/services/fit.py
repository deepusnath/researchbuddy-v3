from __future__ import annotations
import re
from datetime import date

STOP = {"with","from","that","this","into","their","about","under","using","through","research","study","paper","work","theory"}

def tokens(text: str) -> set[str]:
    return {x for x in re.findall(r"[a-z0-9-]{4,}", (text or "").lower()) if x not in STOP}

def overlap(a: str, b: str) -> float:
    A, B = tokens(a), tokens(b)
    if not A or not B: return 0.0
    return len(A & B) / max(1, min(len(A), len(B)))

def _date(v):
    if not v: return None
    return v if isinstance(v,date) else date.fromisoformat(str(v)[:10])

def fit_opportunity(project: dict, opp: dict, today: date | None = None) -> dict:
    today = today or date.today()
    topic = round(overlap(f"{project.get('keywords','')} {project.get('stream','')} {project.get('research_question','')}", f"{opp.get('keywords','')} {opp.get('requirement','')}") * 40)
    theory = round(overlap(project.get('theory',''), f"{opp.get('keywords','')} {opp.get('requirement','')}") * 15)
    method = round(overlap(project.get('method',''), f"{opp.get('methods','')} {opp.get('requirement','')}") * 10)
    stage_map = {"Idea":3,"Literature Review":5,"Concept Development":7,"Research Design":8,"Ethics":8,"Data Collection":8,"Analysis":10,"Writing":10,"Internal Review":10,"Ready for Submission":10}
    stage = stage_map.get(project.get('stage'), 6)
    venue = 10
    deadline = _date(opp.get('deadline'))
    if opp.get('status') == "closed" or (deadline and deadline < today): timing = 0
    elif deadline:
        delta = (deadline - today).days
        timing = 15 if delta > 60 else 12 if delta > 30 else 8 if delta > 14 else 4
    else: timing = 6
    score = min(100, topic + theory + method + stage + venue + timing)
    reasons, concerns = [], []
    if topic >= 24: reasons.append("Strong topic alignment with the project.")
    elif topic >= 12: reasons.append("Moderate topic alignment with the project.")
    else: concerns.append("Topic alignment is limited.")
    if theory >= 8: reasons.append("Theoretical framing appears compatible.")
    if method >= 5: reasons.append("The proposed paper or study format appears compatible.")
    elif project.get('method'): concerns.append("Method or article type needs closer checking against the call.")
    if opp.get('verification_status') == "verified": reasons.append("Official source was successfully re-verified by ResearchBuddy.")
    elif opp.get('verification_status') in {"changed","error"}: concerns.append("Opportunity source needs human re-checking before submission planning.")
    if deadline and deadline < today: concerns.append("The stored submission deadline has passed.")
    if project.get('evidence_status') == "proposed": concerns.append("No empirical findings are available; any abstract must remain prospective.")
    if project.get('evidence_status') == "data": concerns.append("Analysis is incomplete; results must not be inferred or invented.")
    return {"score": score, "components": {"topic":topic,"theory":theory,"method":method,"stage":stage,"venue":venue,"timing":timing}, "reasons": reasons, "concerns": concerns}
