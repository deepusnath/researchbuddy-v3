from __future__ import annotations
from collections import Counter
import httpx
from ..config import settings

UA = "ResearchBuddyOS/3.0"

async def search_crossref(query: str, rows: int = 12) -> list[dict]:
    params={"query.bibliographic":query,"rows":rows,"select":"DOI,title,author,container-title,published,is-referenced-by-count,URL,type"}
    if settings.crossref_mailto: params["mailto"] = settings.crossref_mailto
    async with httpx.AsyncClient(timeout=20, headers={"User-Agent":UA}) as client:
        r=await client.get("https://api.crossref.org/works", params=params); r.raise_for_status(); items=r.json()["message"]["items"]
    out=[]
    for x in items:
        parts=x.get("published",{}).get("date-parts",[[None]])[0]
        out.append({"provider":"Crossref","id":x.get("DOI"),"title":(x.get("title") or [""])[0],"venue":(x.get("container-title") or [""])[0],"year":parts[0] if parts else None,"citation_count":x.get("is-referenced-by-count",0),"url":x.get("URL"),"type":x.get("type")})
    return out

async def search_openalex(query: str, rows: int = 12) -> list[dict]:
    params={"search":query,"per_page":min(rows,100)}
    if settings.openalex_api_key: params["api_key"]=settings.openalex_api_key
    async with httpx.AsyncClient(timeout=20, headers={"User-Agent":UA}) as client:
        r=await client.get("https://api.openalex.org/works",params=params);r.raise_for_status();items=r.json().get("results",[])
    return [{"provider":"OpenAlex","id":x.get("id"),"title":x.get("display_name"),"venue":((x.get("primary_location") or {}).get("source") or {}).get("display_name",""),"year":x.get("publication_year"),"citation_count":x.get("cited_by_count",0),"url":(x.get("primary_location") or {}).get("landing_page_url") or x.get("doi"),"type":x.get("type")} for x in items]

async def search_semantic_scholar(query: str, rows: int = 12) -> list[dict]:
    headers={"User-Agent":UA}
    if settings.semantic_scholar_api_key: headers["x-api-key"] = settings.semantic_scholar_api_key
    params={"query":query,"limit":min(rows,100),"fields":"title,year,venue,url,citationCount,publicationTypes"}
    async with httpx.AsyncClient(timeout=20,headers=headers) as client:
        r=await client.get("https://api.semanticscholar.org/graph/v1/paper/search",params=params);r.raise_for_status();items=r.json().get("data",[])
    return [{"provider":"Semantic Scholar","id":x.get("paperId"),"title":x.get("title"),"venue":x.get("venue"),"year":x.get("year"),"citation_count":x.get("citationCount",0),"url":x.get("url"),"type":", ".join(x.get("publicationTypes") or [])} for x in items]

async def journal_radar(query: str) -> list[dict]:
    works = await search_crossref(query, rows=40)
    counts = Counter(w["venue"] for w in works if w.get("venue"))
    return [{"journal":name,"matching_recent_records":count,"evidence":"Crossref works matching the project query"} for name,count in counts.most_common(12)]
