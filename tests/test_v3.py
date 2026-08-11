import json, sqlite3
from datetime import date, timedelta
from app.db import SCHEMA, one
from app.services.library import canonical_orcid, save_item
from app.services.intelligence import rebuild_graph, portfolio_strategy, researcher_brief
from app.main import app

def db():
    conn=sqlite3.connect(":memory:");conn.row_factory=sqlite3.Row;conn.executescript(SCHEMA)
    conn.execute("INSERT INTO users(id,name,email,password_hash,created_at) VALUES(1,'R','r@example.org','x','now')")
    conn.execute("INSERT INTO research_profiles(user_id,updated_at) VALUES(1,'now')")
    conn.execute("""INSERT INTO projects(id,user_id,title,stream,stage,research_question,keywords,theory,method,evidence_status,contribution,created_at,updated_at)
      VALUES(1,1,'AI and autonomy','AI work','Literature Review','How does AI affect autonomy?','AI; autonomy','Self-Determination Theory','systematic review','conceptual','','now','now')""")
    conn.commit();return conn

def test_library_is_idempotent_and_preserves_provenance():
    conn=db();item={"provider":"Crossref","id":"10.1/example","doi":"10.1/example","title":"A grounded work","venue":"Journal","year":2025}
    first=save_item(conn,1,item,1);second=save_item(conn,1,{**item,"citation_count":4},1)
    assert first["id"]==second["id"]
    assert second["citation_count"]==4
    assert second["evidence_status"]=="metadata_only"
    assert len(second["sources"])==1 and second["deduplication"]["matched_by"]=="provider_id"

def test_library_deduplicates_exact_doi_and_flags_uncertain_title_year():
    conn=db()
    first=save_item(conn,1,{"provider":"Crossref","id":"crossref-1","doi":"10.1000/shared","title":"Exact DOI work","year":2026,"raw_payload":{"source":"crossref"}},1)
    second=save_item(conn,1,{"provider":"OpenAlex","id":"openalex-1","doi":"https://doi.org/10.1000/SHARED","title":"Provider title variant","year":2026,"raw_payload":{"source":"openalex"}},1)
    assert first["id"]==second["id"] and len(second["sources"])==2
    assert {json.loads(source["raw_payload"])["source"] for source in second["sources"]}=={"crossref","openalex"}
    left=save_item(conn,1,{"provider":"Crossref","id":"left","doi":"10.1000/left","title":"Ambiguous shared title","year":2025},1)
    right=save_item(conn,1,{"provider":"OpenAlex","id":"right","doi":"10.1000/right","title":"Ambiguous Shared Title!","year":2025},1)
    assert left["id"]!=right["id"]
    assert right["deduplication"]["possible_duplicates"]==[{"id":left["id"],"conflicting_doi":True}]

def test_orcid_validation():
    assert canonical_orcid("https://orcid.org/0000-0002-1825-0097")=="0000-0002-1825-0097"
    try:canonical_orcid("not-an-orcid")
    except ValueError:pass
    else:raise AssertionError("invalid ORCID accepted")

def test_graph_strategy_and_brief_are_grounded_in_stored_data():
    conn=db();save_item(conn,1,{"provider":"Crossref","id":"w1","title":"Autonomy at work","venue":"Journal"},1)
    graph=rebuild_graph(conn,1)
    assert graph["nodes"]>=5 and graph["edges"]>=4
    strategy=portfolio_strategy(conn,1)
    assert strategy["priorities"][0]["linked_works"]==1
    assert "heuristic" in strategy["integrity_note"]
    due=(date.today()+timedelta(days=2)).isoformat()
    conn.execute("INSERT INTO calendar_events(user_id,title,event_type,due_on,status,source,created_at,updated_at) VALUES(1,'Review synthesis','research',?,'pending','manual','now','now')",(due,));conn.commit()
    brief=researcher_brief(conn,1,"daily")
    assert brief["upcoming"][0]["title"]=="Review synthesis"
    assert one(conn,"SELECT id FROM researcher_briefs WHERE user_id=1")

def test_v3_api_surface_is_registered():
    paths=set(app.openapi()["paths"])
    expected={"/api/v3/library","/api/v3/orcid/import","/api/v3/knowledge-graph","/api/v3/intelligence","/api/v3/radar/conferences","/api/v3/radar/journals","/api/v3/calendar","/api/v3/briefs/{cadence}"}
    assert expected <= paths
