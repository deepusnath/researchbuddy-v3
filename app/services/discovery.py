from __future__ import annotations
import re, sqlite3
from urllib.parse import urlparse
import httpx
from ..config import settings
from ..db import one
from ..auth import now_iso

async def discover_web_candidates(conn: sqlite3.Connection, project: dict, kind: str = "all", count: int = 8) -> list[dict]:
    if not settings.brave_search_api_key:
        raise RuntimeError("BRAVE_SEARCH_API_KEY is not configured. Add it to .env or add official CFP URLs manually.")
    type_terms = "conference call for papers" if kind == "conference" else "journal special issue call for papers" if kind == "journal" else "call for papers conference journal special issue"
    key_terms = " ".join((project.get("keywords") or "").split()[:8])
    q=f'"call for papers" {type_terms} {key_terms}'
    headers={"Accept":"application/json","X-Subscription-Token":settings.brave_search_api_key,"User-Agent":"ResearchBuddyOS/2.0"}
    async with httpx.AsyncClient(timeout=20,headers=headers) as client:
        r=await client.get("https://api.search.brave.com/res/v1/web/search",params={"q":q,"count":min(count,20),"safesearch":"moderate"});r.raise_for_status();results=(r.json().get("web") or {}).get("results",[])
    out=[]
    for item in results:
        url=item.get("url") or "";title=item.get("title") or "Untitled CFP candidate";desc=re.sub(r"<[^>]+>"," ",item.get("description") or "");domain=urlparse(url).netloc;now=now_iso()
        cur=conn.execute("""INSERT INTO opportunities(owner_user_id,title,venue,publisher,opportunity_type,status,requirement,keywords,methods,official_url,source_type,source_label,verification_status,verification_note,discovered_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",(project["user_id"],title[:300],domain,domain,"CFP candidate","candidate",desc[:1500],project.get("keywords",''),project.get("method",''),url,"Web discovery candidate",domain,"unverified","Discovered by web search. Human verification is required before treating this as an official CFP.","Brave Search",now,now));conn.commit();out.append(one(conn,"SELECT * FROM opportunities WHERE id=?",(cur.lastrowid,)))
    return out
