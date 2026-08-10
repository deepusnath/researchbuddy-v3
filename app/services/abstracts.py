from __future__ import annotations
import httpx
from ..config import settings
from .fit import fit_opportunity

def grounded_scaffold(project: dict, opp: dict) -> str:
    status = project.get("evidence_status")
    if status == "conceptual":
        evidence = f"This is a conceptual contribution and does not claim empirical findings. The stored contribution is: {project.get('contribution') or '[contribution still needs to be specified]'} ."
    elif status == "proposed":
        evidence = "The empirical study is proposed. No results are claimed because data and analysis are not yet complete."
    elif status == "data":
        evidence = "Data collection is complete, but analysis is ongoing. No result is inferred or invented in this draft."
    else:
        evidence = f"Only the following stored project result/contribution may be treated as known: {project.get('contribution') or '[no verified result stored]'}."
    return f"""WORKING TITLE
{project.get('title')}: A Submission Positioned for {opp.get('venue')}

ABSTRACT SCAFFOLD
This submission addresses the research question: {project.get('research_question') or '[research question required]'}. Situated within {project.get('stream') or '[research stream required]'}, the work draws on {project.get('theory') or '[theory/framework required]'} and uses a {project.get('method') or '[method required]'} approach.

{evidence}

For the opportunity \"{opp.get('title')}\", the manuscript should be positioned around the call's documented emphasis on: {opp.get('keywords') or opp.get('requirement')}. The contribution statement should explain precisely what changes in theory, evidence, design or practice because of this work.

INTEGRITY STATUS
[KNOWN] Project fields above come from the ResearchBuddy workspace.
[PROPOSED] Venue-specific positioning is a recommendation, not a finding.
[MISSING] Any empirical result not explicitly stored remains missing.
[SOURCE] Opportunity source: {opp.get('official_url')}
"""

async def generate_abstract(project: dict, opp: dict, use_llm: bool = False) -> dict:
    scaffold = grounded_scaffold(project, opp)
    fit = fit_opportunity(project, opp)
    if not use_llm or not (settings.llm_api_base and settings.llm_api_key and settings.llm_model):
        return {"mode": "deterministic", "fit": fit, "abstract": scaffold, "integrity": "No unstored empirical findings were generated."}
    system = "You are ResearchBuddy's Abstract Agent. Rewrite only from supplied project facts and CFP facts. Never invent results, sample sizes, statistics, citations, rankings, deadlines or methods. Mark missing facts explicitly."
    payload = {"model": settings.llm_model, "temperature": 0.2, "messages": [{"role": "system", "content": system}, {"role": "user", "content": scaffold + "\n\nRewrite as a concise academic abstract appropriate to the opportunity while preserving integrity markers in a short note after the abstract."}]}
    headers = {"Authorization": f"Bearer {settings.llm_api_key}", "Content-Type": "application/json"}
    async with httpx.AsyncClient(timeout=45) as client:
        r = await client.post(settings.llm_api_base.rstrip('/') + "/chat/completions", headers=headers, json=payload)
        r.raise_for_status()
        text = r.json()["choices"][0]["message"]["content"]
    return {"mode": "llm", "fit": fit, "abstract": text, "integrity": "LLM was constrained to stored project and CFP facts."}
