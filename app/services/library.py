from __future__ import annotations
import json, re, sqlite3
import httpx
from ..auth import now_iso
from ..config import settings
from ..db import one

ORCID_RE=re.compile(r"^(?:https?://orcid\.org/)?(\d{4}-\d{4}-\d{4}-\d{3}[\dX])$",re.I)

def canonical_orcid(value: str) -> str:
    match=ORCID_RE.match((value or "").strip())
    if not match: raise ValueError("Invalid ORCID iD format")
    return match.group(1).upper()

def save_item(conn: sqlite3.Connection, user_id: int, item: dict, project_id: int|None=None) -> dict:
    provider=(item.get("provider") or "manual").strip()
    external_id=str(item.get("id") or item.get("external_id") or item.get("doi") or item.get("url") or "").strip()
    title=(item.get("title") or "").strip()
    if not title: raise ValueError("Literature title is required")
    if not external_id: external_id=f"manual:{title.lower()}"
    now=now_iso(); authors=item.get("authors") or ""
    if isinstance(authors,list): authors="; ".join(a if isinstance(a,str) else " ".join(filter(None,[a.get("given"),a.get("family")])) for a in authors)
    values=(project_id, item.get("doi") or "", title, authors, item.get("abstract") or "", item.get("venue") or "", item.get("year") or item.get("publication_year"), int(item.get("citation_count") or 0), item.get("type") or "", item.get("url") or "", item.get("tags") or "", item.get("notes") or "", item.get("evidence_status") or "metadata_only", json.dumps(item,default=str), now)
    conn.execute("""INSERT INTO literature_items(user_id,project_id,provider,external_id,doi,title,authors,abstract,venue,publication_year,citation_count,item_type,url,tags,notes,evidence_status,source_payload,created_at,updated_at)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id,provider,external_id) DO UPDATE SET
      project_id=COALESCE(excluded.project_id,literature_items.project_id),doi=excluded.doi,title=excluded.title,authors=excluded.authors,abstract=excluded.abstract,venue=excluded.venue,publication_year=excluded.publication_year,citation_count=excluded.citation_count,item_type=excluded.item_type,url=excluded.url,source_payload=excluded.source_payload,updated_at=excluded.updated_at""",
      (user_id,project_id,provider,external_id,*values[1:-1],now,now))
    conn.commit(); return one(conn,"SELECT * FROM literature_items WHERE user_id=? AND provider=? AND external_id=?",(user_id,provider,external_id))

async def fetch_orcid_works(orcid: str) -> tuple[dict,list[dict]]:
    oid=canonical_orcid(orcid); headers={"Accept":"application/vnd.orcid+json","User-Agent":"ResearchBuddyOS/3.0"}
    async with httpx.AsyncClient(timeout=25,headers=headers) as client:
        pr=await client.get(f"https://pub.orcid.org/v3.0/{oid}/person"); pr.raise_for_status()
        wr=await client.get(f"https://pub.orcid.org/v3.0/{oid}/works"); wr.raise_for_status()
    person=pr.json(); name=person.get("name") or {}
    profile={"orcid":oid,"name":" ".join(filter(None,[(name.get('given-names') or {}).get('value'),(name.get('family-name') or {}).get('value')]))}
    items=[]
    for group in wr.json().get("group",[]):
        summaries=group.get("work-summary") or []
        if not summaries: continue
        w=summaries[0]; ext={x.get("external-id-type"):x.get("external-id-value") for x in (w.get("external-ids") or {}).get("external-id",[])}
        year=(((w.get("publication-date") or {}).get("year") or {}).get("value"))
        items.append({"provider":"ORCID","id":str(w.get("put-code") or ext.get("doi") or ""),"doi":ext.get("doi","").lower(),"title":((w.get("title") or {}).get("title") or {}).get("value","") ,"venue":(w.get("journal-title") or {}).get("value","") ,"year":int(year) if year and str(year).isdigit() else None,"type":w.get("type","") ,"url":((w.get("url") or {}).get("value")) or (f"https://doi.org/{ext['doi']}" if ext.get("doi") else ""),"evidence_status":"orcid_asserted"})
    return profile,items

async def import_orcid(conn: sqlite3.Connection,user_id:int,orcid:str,project_id:int|None=None)->dict:
    profile,items=await fetch_orcid_works(orcid)
    saved=[save_item(conn,user_id,item,project_id) for item in items if item.get("title")]
    conn.execute("UPDATE research_profiles SET orcid=?,updated_at=? WHERE user_id=?",(profile["orcid"],now_iso(),user_id));conn.commit()
    return {"profile":profile,"imported":len(saved),"items":saved,"integrity_note":"Imported bibliographic claims are attributed to the public ORCID record and are not independently validated."}
