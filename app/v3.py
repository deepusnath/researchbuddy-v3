from __future__ import annotations
import json, sqlite3
from datetime import date
from typing import Any, Literal, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from .auth import get_current_user, now_iso
from .db import get_conn, all_rows, one
from .services.intelligence import rebuild_graph, portfolio_strategy, researcher_brief
from .services.library import save_item, import_orcid
from .services.scholarly import search_crossref, search_openalex, search_semantic_scholar, journal_radar
from .services.bibliography import deduplicate_records
from .services.provider_http import ProviderError
from .services.verifier import DeadlineReviewError, apply_user_deadline_review, review_deadline_candidate

router=APIRouter(prefix="/api/v3",tags=["V3"])

class LibraryIn(BaseModel):
    project_id: Optional[int]=None
    provider: str="manual"; external_id: str=""; doi: str=""; title: str
    authors: Any=""; abstract: str=""; venue: str=""; publication_year: Optional[int]=None
    citation_count: Optional[int]=None; item_type: str=""; url: str=""; tags: str=""; notes: str=""
    evidence_status: str="metadata_only"

class SaveSearchIn(BaseModel):
    item: dict; project_id: Optional[int]=None

class OrcidIn(BaseModel):
    orcid: str; project_id: Optional[int]=None

class EventIn(BaseModel):
    title: str; due_on: date; event_type: str="research"; project_id: Optional[int]=None
    opportunity_id: Optional[int]=None; status: str="pending"; notes: str=""

class DeadlineReviewIn(BaseModel):
    action: Literal["accept","reject"]
    candidate: date

def _owned_project(conn,uid,pid):
    if pid and not one(conn,"SELECT id FROM projects WHERE id=? AND user_id=?",(pid,uid)): raise HTTPException(404,"Project not found")

def _project_opportunities(conn,user_id,where_sql,params=()):
    rows=all_rows(conn,f"SELECT * FROM opportunities WHERE (owner_user_id IS NULL OR owner_user_id=?) AND ({where_sql})",(user_id,*params))
    reviews={row["opportunity_id"]:row for row in all_rows(conn,"SELECT * FROM opportunity_deadline_reviews WHERE user_id=?",(user_id,))}
    projected=[apply_user_deadline_review(row,reviews.get(row["id"])) for row in rows]
    return sorted(projected,key=lambda row:(row.get("effective_deadline") is None,row.get("effective_deadline") or "",row["id"]))

@router.get("/library")
def library(project_id:Optional[int]=None,user:dict=Depends(get_current_user),conn:sqlite3.Connection=Depends(get_conn)):
    sql="SELECT * FROM literature_items WHERE user_id=?"; params=[user["id"]]
    if project_id: sql+=" AND project_id=?"; params.append(project_id)
    items=all_rows(conn,sql+" ORDER BY publication_year DESC,updated_at DESC",tuple(params))
    for item in items:item["sources"]=all_rows(conn,"SELECT provider,external_id,doi,raw_payload,retrieved_at FROM literature_sources WHERE literature_item_id=? ORDER BY provider,external_id",(item["id"],))
    return items

@router.post("/library")
def add_library(body:LibraryIn,user:dict=Depends(get_current_user),conn:sqlite3.Connection=Depends(get_conn)):
    _owned_project(conn,user["id"],body.project_id)
    try: return save_item(conn,user["id"],body.model_dump(),body.project_id)
    except ValueError as e: raise HTTPException(400,str(e))

@router.post("/library/save-search-result")
def save_search(body:SaveSearchIn,user:dict=Depends(get_current_user),conn:sqlite3.Connection=Depends(get_conn)):
    _owned_project(conn,user["id"],body.project_id)
    try:return save_item(conn,user["id"],body.item,body.project_id)
    except ValueError as e:raise HTTPException(400,str(e))

@router.delete("/library/{item_id}")
def delete_library(item_id:int,user:dict=Depends(get_current_user),conn:sqlite3.Connection=Depends(get_conn)):
    conn.execute("DELETE FROM literature_items WHERE id=? AND user_id=?",(item_id,user["id"]));conn.commit();return {"ok":True}

@router.get("/scholar/search")
async def multi_search(q:str,providers:str="crossref,openalex,semantic_scholar",rows:int=Query(12,ge=1,le=50),user:dict=Depends(get_current_user)):
    if not q.strip():raise HTTPException(400,"Query required")
    funcs={"crossref":search_crossref,"openalex":search_openalex,"semantic_scholar":search_semantic_scholar};out={};combined=[]
    for provider in dict.fromkeys(x.strip() for x in providers.split(",") if x.strip()):
        if provider not in funcs:raise HTTPException(400,f"Unknown provider: {provider}")
        try:
            items=await funcs[provider](q,rows);out[provider]={"items":items,"error":None};combined.extend(items)
        except ProviderError as e:out[provider]={"items":[],"error":e.as_dict()}
        except Exception:out[provider]={"items":[],"error":{"provider":provider,"code":"adapter_error","message":"Provider response could not be normalized","retryable":False}}
    return {"query":q,"providers":out,"deduplication":deduplicate_records(combined),"integrity_note":"Results are attributed provider metadata. Exact DOI/provider-ID duplicates are collapsed; uncertain title/year matches remain separate and flagged. Verify full text before scholarly use."}

@router.post("/orcid/import")
async def orcid_import(body:OrcidIn,user:dict=Depends(get_current_user),conn:sqlite3.Connection=Depends(get_conn)):
    _owned_project(conn,user["id"],body.project_id)
    try:return await import_orcid(conn,user["id"],body.orcid,body.project_id)
    except ValueError as e:raise HTTPException(400,str(e))
    except ProviderError as e:raise HTTPException(503,e.as_dict())
    except Exception:raise HTTPException(502,"ORCID response could not be normalized")

@router.post("/knowledge-graph/rebuild")
def graph_rebuild(user:dict=Depends(get_current_user),conn:sqlite3.Connection=Depends(get_conn)):return rebuild_graph(conn,user["id"])

@router.get("/knowledge-graph")
def graph(user:dict=Depends(get_current_user),conn:sqlite3.Connection=Depends(get_conn)):
    nodes=all_rows(conn,"SELECT * FROM graph_nodes WHERE user_id=? ORDER BY node_type,label",(user["id"],));edges=all_rows(conn,"SELECT * FROM graph_edges WHERE user_id=?",(user["id"],))
    for n in nodes:
        try:n["metadata"]=json.loads(n["metadata"])
        except json.JSONDecodeError:pass
    return {"nodes":nodes,"edges":edges}

@router.get("/intelligence")
def intelligence(user:dict=Depends(get_current_user),conn:sqlite3.Connection=Depends(get_conn)):
    strategy=portfolio_strategy(conn,user["id"]); graph_counts=rebuild_graph(conn,user["id"])
    venues=all_rows(conn,"SELECT venue,COUNT(*) AS works,SUM(citation_count) AS citations FROM literature_items WHERE user_id=? AND venue!='' GROUP BY venue ORDER BY works DESC LIMIT 10",(user["id"],))
    return {"portfolio":strategy,"knowledge_graph":graph_counts,"venue_signals":venues,"integrity_note":"Signals summarize stored metadata; they do not rank researcher quality or predict publication success."}

@router.get("/portfolio/strategy")
def strategy(user:dict=Depends(get_current_user),conn:sqlite3.Connection=Depends(get_conn)):return portfolio_strategy(conn,user["id"])

@router.get("/radar/conferences")
def conference_radar(user:dict=Depends(get_current_user),conn:sqlite3.Connection=Depends(get_conn)):
    return _project_opportunities(conn,user["id"],"lower(opportunity_type) LIKE '%conference%'")

@router.get("/radar/journals")
async def journals(q:str="",user:dict=Depends(get_current_user),conn:sqlite3.Connection=Depends(get_conn)):
    calls=_project_opportunities(conn,user["id"],"lower(opportunity_type) LIKE '%journal%' OR lower(opportunity_type) LIKE '%special%'")
    evidence=[]
    if q:
        try:evidence=await journal_radar(q)
        except Exception:pass
    return {"calls":calls,"publication_signals":evidence,"integrity_note":"Publication signals are descriptive metadata counts, not journal recommendations or quality rankings."}

@router.get("/opportunities/{opportunity_id}/verification-history")
def verification_history(opportunity_id:int,before_id:Optional[int]=None,limit:int=Query(50,ge=1,le=200),user:dict=Depends(get_current_user),conn:sqlite3.Connection=Depends(get_conn)):
    if not one(conn,"SELECT id FROM opportunities WHERE id=? AND (owner_user_id IS NULL OR owner_user_id=?)",(opportunity_id,user["id"])):raise HTTPException(404,"Opportunity not found")
    sql="SELECT * FROM verification_history WHERE opportunity_id=? AND (user_id IS NULL OR user_id=?)";params=[opportunity_id,user["id"]]
    if before_id:sql+=" AND id<?";params.append(before_id)
    rows=all_rows(conn,sql+" ORDER BY id DESC LIMIT ?",tuple(params+[limit+1]));has_more=len(rows)>limit;rows=rows[:limit]
    for row in rows:
        for field in ("redirect_chain","deadline_candidates","extraction_evidence"):
            try:row[field]=json.loads(row[field])
            except (json.JSONDecodeError,TypeError):pass
    return {"items":rows,"next_cursor":rows[-1]["id"] if has_more and rows else None,"has_more":has_more}

@router.post("/opportunities/{opportunity_id}/deadline-review")
def review_deadline(opportunity_id:int,body:DeadlineReviewIn,user:dict=Depends(get_current_user),conn:sqlite3.Connection=Depends(get_conn)):
    try:return review_deadline_candidate(conn,user["id"],opportunity_id,body.candidate.isoformat(),body.action)
    except DeadlineReviewError as exc:raise HTTPException(exc.status_code,str(exc))

@router.get("/calendar")
def calendar(start:Optional[date]=None,end:Optional[date]=None,user:dict=Depends(get_current_user),conn:sqlite3.Connection=Depends(get_conn)):
    sql="SELECT * FROM calendar_events WHERE user_id=?";params=[user["id"]]
    if start:sql+=" AND due_on>=?";params.append(start.isoformat())
    if end:sql+=" AND due_on<=?";params.append(end.isoformat())
    return all_rows(conn,sql+" ORDER BY due_on",tuple(params))

@router.post("/calendar")
def add_event(body:EventIn,user:dict=Depends(get_current_user),conn:sqlite3.Connection=Depends(get_conn)):
    _owned_project(conn,user["id"],body.project_id);now=now_iso()
    cur=conn.execute("INSERT INTO calendar_events(user_id,project_id,opportunity_id,title,event_type,due_on,status,source,notes,created_at,updated_at) VALUES(?,?,?,?,?,?,?,'manual',?,?,?)",(user["id"],body.project_id,body.opportunity_id,body.title,body.event_type,body.due_on.isoformat(),body.status,body.notes,now,now));conn.commit()
    return one(conn,"SELECT * FROM calendar_events WHERE id=?",(cur.lastrowid,))

@router.post("/calendar/sync-shortlists")
def sync_shortlists(user:dict=Depends(get_current_user),conn:sqlite3.Connection=Depends(get_conn)):
    created=0;now=now_iso()
    for row in all_rows(conn,"""SELECT s.project_id,o.id opportunity_id,o.title,
        CASE WHEN r.action='accept' AND r.candidate_deadline=o.deadline_candidate
          AND r.source_hash=o.source_hash AND r.final_url=o.verification_final_url
          THEN r.candidate_deadline ELSE o.deadline END deadline,
        CASE WHEN r.action='accept' AND r.candidate_deadline=o.deadline_candidate
          AND r.source_hash=o.source_hash AND r.final_url=o.verification_final_url
          THEN 1 ELSE 0 END accepted
        FROM shortlists s JOIN opportunities o ON o.id=s.opportunity_id
        LEFT JOIN opportunity_deadline_reviews r ON r.user_id=s.user_id AND r.opportunity_id=o.id
        WHERE s.user_id=? AND (o.deadline IS NOT NULL OR (r.action='accept' AND r.candidate_deadline=o.deadline_candidate
          AND r.source_hash=o.source_hash AND r.final_url=o.verification_final_url))""",(user["id"],)):
        source="human_verified_deadline" if row["accepted"] else "shortlist"
        notes="Deadline accepted from retained source evidence by this researcher." if row["accepted"] else "Verify the official deadline before acting."
        existing=one(conn,"SELECT id FROM calendar_events WHERE user_id=? AND opportunity_id=? AND event_type='submission_deadline' AND source IN ('shortlist','human_verified_deadline')",(user["id"],row["opportunity_id"]))
        if existing:
            conn.execute("UPDATE calendar_events SET due_on=?,source=?,notes=?,updated_at=? WHERE id=?",(row["deadline"],source,notes,now,existing["id"]))
        else:
            conn.execute("INSERT INTO calendar_events(user_id,project_id,opportunity_id,title,event_type,due_on,status,source,notes,created_at,updated_at) VALUES(?,?,?,?,? ,?,'pending',?,?,?,?)",(user["id"],row["project_id"],row["opportunity_id"],row["title"],"submission_deadline",row["deadline"],source,notes,now,now));created+=1
    conn.commit();return {"created":created}

@router.post("/briefs/{cadence}")
def brief(cadence:str,user:dict=Depends(get_current_user),conn:sqlite3.Connection=Depends(get_conn)):
    try:return researcher_brief(conn,user["id"],cadence)
    except ValueError as e:raise HTTPException(400,str(e))
