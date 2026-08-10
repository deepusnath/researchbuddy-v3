from __future__ import annotations
import json, re, sqlite3
from collections import Counter
from datetime import date, timedelta
from ..auth import now_iso
from ..db import all_rows, one

def _terms(value: str) -> list[str]:
    return [x.strip() for x in re.split(r"[;,]", value or "") if x.strip()]

def rebuild_graph(conn: sqlite3.Connection, user_id: int) -> dict:
    conn.execute("DELETE FROM graph_nodes WHERE user_id=?", (user_id,))
    now = now_iso()
    nodes: dict[tuple[str,str], int] = {}
    def node(kind: str, key: str, label: str, metadata=None) -> int:
        k=(kind,key.lower().strip())
        if k in nodes: return nodes[k]
        cur=conn.execute("INSERT INTO graph_nodes(user_id,node_type,key,label,metadata,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
            (user_id,kind,k[1],label,json.dumps(metadata or {}),now,now))
        nodes[k]=cur.lastrowid
        return cur.lastrowid
    def edge(a:int,b:int,relation:str,evidence:str=""):
        conn.execute("INSERT OR IGNORE INTO graph_edges(user_id,source_node_id,target_node_id,relation,evidence,created_at) VALUES(?,?,?,?,?,?)",
            (user_id,a,b,relation,evidence,now))
    for p in all_rows(conn,"SELECT * FROM projects WHERE user_id=?",(user_id,)):
        pn=node("project",str(p["id"]),p["title"],{"stage":p["stage"],"evidence_status":p["evidence_status"]})
        for kind, field in (("topic","keywords"),("theory","theory"),("method","method")):
            for term in _terms(p[field]): edge(pn,node(kind,term,term),f"uses_{kind}",f"project:{p['id']}")
    for w in all_rows(conn,"SELECT * FROM literature_items WHERE user_id=?",(user_id,)):
        wn=node("work",str(w["id"]),w["title"],{"provider":w["provider"],"year":w["publication_year"]})
        if w.get("project_id"):
            pn=nodes.get(("project",str(w["project_id"])))
            if pn: edge(pn,wn,"supported_by",f"library:{w['id']}")
        if w.get("venue"): edge(wn,node("venue",w["venue"],w["venue"]),"published_in",f"library:{w['id']}")
    conn.commit()
    return {"nodes":len(nodes),"edges":one(conn,"SELECT COUNT(*) AS n FROM graph_edges WHERE user_id=?",(user_id,))["n"]}

def portfolio_strategy(conn: sqlite3.Connection, user_id: int) -> dict:
    projects=all_rows(conn,"SELECT * FROM projects WHERE user_id=? ORDER BY updated_at DESC",(user_id,))
    works=all_rows(conn,"SELECT * FROM literature_items WHERE user_id=?",(user_id,))
    linked=Counter(w["project_id"] for w in works if w.get("project_id"))
    priorities=[]
    for p in projects:
        gaps=[]
        if linked[p["id"]] < 3: gaps.append("Build a stronger linked literature base (target at least 3 core works).")
        if not p["research_question"].strip(): gaps.append("Define a specific research question.")
        if not p["theory"].strip(): gaps.append("Choose and justify a theoretical lens.")
        if p["evidence_status"] in {"proposed","data"}: gaps.append("Keep claims prospective until results are verified.")
        stage_score={"Ready for Submission":90,"Internal Review":82,"Writing":72,"Analysis":62,"Data Collection":50,"Research Design":42,"Concept Development":35,"Literature Review":30,"Idea":20}.get(p["stage"],25)
        priorities.append({"project_id":p["id"],"title":p["title"],"readiness":stage_score,"linked_works":linked[p["id"]],"actions":gaps or ["Prepare venue-specific positioning and internal review."]})
    priorities.sort(key=lambda x:x["readiness"],reverse=True)
    return {"generated_at":now_iso(),"integrity_note":"Readiness is a workflow heuristic, not an assessment of research quality or predicted acceptance.","priorities":priorities}

def researcher_brief(conn: sqlite3.Connection, user_id: int, cadence: str="daily") -> dict:
    if cadence not in {"daily","weekly"}: raise ValueError("cadence must be daily or weekly")
    today=date.today(); horizon=today+timedelta(days=7 if cadence=="daily" else 30)
    events=all_rows(conn,"SELECT * FROM calendar_events WHERE user_id=? AND status!='done' AND due_on BETWEEN ? AND ? ORDER BY due_on",(user_id,today.isoformat(),horizon.isoformat()))
    strategy=portfolio_strategy(conn,user_id)
    alerts=all_rows(conn,"SELECT * FROM notifications WHERE user_id=? AND read=0 ORDER BY created_at DESC LIMIT 8",(user_id,))
    payload={"cadence":cadence,"period_start":today.isoformat(),"generated_at":now_iso(),"upcoming":events,"alerts":alerts,"portfolio_priorities":strategy["priorities"][:3],"integrity_note":strategy["integrity_note"]}
    content=json.dumps(payload)
    conn.execute("INSERT INTO researcher_briefs(user_id,cadence,period_start,content,generated_at) VALUES(?,?,?,?,?) ON CONFLICT(user_id,cadence,period_start) DO UPDATE SET content=excluded.content,generated_at=excluded.generated_at",(user_id,cadence,today.isoformat(),content,payload["generated_at"]))
    conn.commit(); return payload
