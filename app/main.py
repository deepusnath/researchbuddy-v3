from __future__ import annotations
import hashlib, sqlite3
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit
from fastapi import FastAPI, Depends, Header, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, field_validator
from .auth import get_current_user, hash_password, verify_password, issue_session, now_iso
from .db import init_db, get_conn, connect, one, all_rows, database_backend
from .seed import seed_global_opportunities, seed_demo_user
from .services.fit import fit_opportunity
from .services.verifier import apply_user_deadline_review, verify_opportunity, verify_all
from .services.scholarly import search_crossref, search_openalex, search_semantic_scholar, journal_radar
from .services.provider_http import ProviderError
from .services.discovery import discover_web_candidates
from .services.abstracts import generate_abstract
from .scheduler import run_maintenance, start_scheduler, stop_scheduler
from .config import settings
from .maintenance_auth import verify_maintenance_credential
from .v3 import router as v3_router

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    with connect() as conn:
        seed_global_opportunities(conn)
    start_scheduler()
    yield
    stop_scheduler()

app = FastAPI(title="ResearchBuddy OS V3", version="3.3.0", lifespan=lifespan)
app.include_router(v3_router)

@app.middleware("http")
async def security_headers(request,call_next):
    response=await call_next(request)
    response.headers["X-Content-Type-Options"]="nosniff"
    response.headers["X-Frame-Options"]="DENY"
    response.headers["Referrer-Policy"]="strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"]="camera=(), microphone=(), geolocation=()"
    if request.url.scheme=="https" or request.headers.get("x-forwarded-proto")=="https":
        response.headers["Strict-Transport-Security"]="max-age=31536000; includeSubDomains"
    return response

class AuthIn(BaseModel):
    email: str
    password: str
    name: str = "Researcher"

class ProfileIn(BaseModel):
    institution: str = ""
    role: str = ""
    orcid: str = ""
    streams: str = ""
    theories: str = ""
    methods: str = ""
    goals: str = ""
    venue_preferences: str = ""

class ProjectIn(BaseModel):
    title: str
    stream: str = ""
    stage: str = "Idea"
    research_question: str = ""
    keywords: str = ""
    theory: str = ""
    method: str = ""
    evidence_status: str = "proposed"
    contribution: str = ""

class OpportunityIn(BaseModel):
    title: str
    venue: str
    publisher: str = ""
    opportunity_type: str = "CFP"
    status: str = "candidate"
    opens_on: Optional[date] = None
    deadline: Optional[date] = None
    requirement: str = ""
    keywords: str = ""
    methods: str = ""
    official_url: str
    source_type: str = "User-supplied official URL"
    source_label: str = ""

    @field_validator("official_url")
    @classmethod
    def public_web_url(cls, value: str) -> str:
        try:
            parsed = urlsplit(value)
        except ValueError as exc:
            raise ValueError("Official URL is malformed") from exc
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Official URL must be an HTTP(S) URL with a hostname and no embedded credentials")
        return value

class AbstractIn(BaseModel):
    project_id: int
    opportunity_id: int
    use_llm: bool = False

class DiscoverIn(BaseModel):
    project_id: int
    kind: str = "all"
    count: int = 8

@app.get("/api/health")
def health(conn=Depends(get_conn)):
    schema_version=one(conn,"SELECT MAX(version) AS version FROM schema_migrations")["version"]
    return {"ok":True,"version":"3.3.0","time":now_iso()+"Z","database":database_backend(),"schema_version":schema_version}

@app.post("/api/internal/maintenance",include_in_schema=False)
def maintenance(authorization:str|None=Header(default=None),x_maintenance_token:str|None=Header(default=None)):
    if not verify_maintenance_credential(authorization,x_maintenance_token):
        raise HTTPException(404,"Not found")
    run_maintenance()
    return {"ok":True,"finished_at":now_iso()+"Z"}

@app.post("/api/auth/register")
def register(body: AuthIn, conn: sqlite3.Connection = Depends(get_conn)):
    email = body.email.strip().lower()
    if len(body.password) < 8:
        raise HTTPException(400, "Password must be at least 8 characters")
    if one(conn, "SELECT id FROM users WHERE email=?", (email,)):
        raise HTTPException(409, "Email already registered")
    cur = conn.execute(
        "INSERT INTO users(name,email,password_hash,created_at) VALUES(?,?,?,?)",
        (body.name.strip() or "Researcher", email, hash_password(body.password), now_iso()),
    )
    uid = cur.lastrowid
    conn.execute("INSERT INTO research_profiles(user_id,updated_at) VALUES(?,?)", (uid, now_iso()))
    conn.commit()
    user = one(conn, "SELECT id,name,email FROM users WHERE id=?", (uid,))
    return {"token": issue_session(conn, uid), "user": user}

@app.post("/api/auth/login")
def login(body:AuthIn,request:Request,conn:sqlite3.Connection=Depends(get_conn)):
    email=body.email.strip().lower();client_ip=request.client.host if request.client else "unknown"
    if settings.trust_proxy_headers and request.headers.get("x-forwarded-for"):client_ip=request.headers["x-forwarded-for"].split(",",1)[0].strip()
    identity=hashlib.sha256(f"{email}|{client_ip}".encode()).hexdigest();utcnow=datetime.now(UTC).replace(tzinfo=None);cutoff=(utcnow-timedelta(minutes=15)).isoformat(timespec="seconds")
    failures=one(conn,"SELECT COUNT(*) AS n FROM auth_attempts WHERE identity_hash=? AND success=0 AND attempted_at>=?",(identity,cutoff))["n"]
    if failures>=10:raise HTTPException(429,"Too many login attempts. Try again later.")
    user = one(conn, "SELECT * FROM users WHERE email=?", (email,))
    if not user or not verify_password(body.password, user["password_hash"]):
        conn.execute("INSERT INTO auth_attempts(identity_hash,attempted_at,success) VALUES(?,?,0)",(identity,now_iso()));conn.commit()
        raise HTTPException(401, "Invalid credentials")
    conn.execute("INSERT INTO auth_attempts(identity_hash,attempted_at,success) VALUES(?,?,1)",(identity,now_iso()));conn.execute("DELETE FROM auth_attempts WHERE attempted_at<?",((utcnow-timedelta(days=1)).isoformat(timespec="seconds"),));conn.commit()
    return {"token": issue_session(conn, user["id"]), "user": {"id": user["id"], "name": user["name"], "email": user["email"]}}

@app.post("/api/auth/logout")
def logout(authorization:str|None=Header(default=None),user:dict=Depends(get_current_user),conn:sqlite3.Connection=Depends(get_conn)):
    token_hash=hashlib.sha256(authorization[7:].encode()).hexdigest()
    conn.execute("DELETE FROM sessions WHERE token_hash=? AND user_id=?",(token_hash,user["id"]));conn.commit()
    return {"ok":True}

@app.get("/api/me")
def me(user: dict = Depends(get_current_user)):
    return user

@app.post("/api/demo/seed")
def demo_seed(user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    seed_demo_user(conn, user)
    return {"ok": True}

@app.get("/api/profile")
def get_profile(user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    return one(conn, "SELECT * FROM research_profiles WHERE user_id=?", (user["id"],))

@app.put("/api/profile")
def put_profile(body: ProfileIn, user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    v = body.model_dump()
    conn.execute(
        """UPDATE research_profiles SET institution=?,role=?,orcid=?,streams=?,theories=?,methods=?,goals=?,venue_preferences=?,updated_at=? WHERE user_id=?""",
        (v["institution"], v["role"], v["orcid"], v["streams"], v["theories"], v["methods"], v["goals"], v["venue_preferences"], now_iso(), user["id"]),
    )
    conn.commit()
    return one(conn, "SELECT * FROM research_profiles WHERE user_id=?", (user["id"],))

@app.get("/api/projects")
def list_projects(user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    return all_rows(conn, "SELECT * FROM projects WHERE user_id=? ORDER BY updated_at DESC", (user["id"],))

@app.post("/api/projects")
def create_project(body: ProjectIn, user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    v = body.model_dump()
    now = now_iso()
    cur = conn.execute(
        """INSERT INTO projects(user_id,title,stream,stage,research_question,keywords,theory,method,evidence_status,contribution,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (user["id"], v["title"], v["stream"], v["stage"], v["research_question"], v["keywords"], v["theory"], v["method"], v["evidence_status"], v["contribution"], now, now),
    )
    conn.commit()
    return one(conn, "SELECT * FROM projects WHERE id=?", (cur.lastrowid,))

@app.put("/api/projects/{project_id}")
def update_project(project_id: int, body: ProjectIn, user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    if not one(conn, "SELECT id FROM projects WHERE id=? AND user_id=?", (project_id, user["id"])):
        raise HTTPException(404, "Project not found")
    v = body.model_dump()
    conn.execute(
        """UPDATE projects SET title=?,stream=?,stage=?,research_question=?,keywords=?,theory=?,method=?,evidence_status=?,contribution=?,updated_at=? WHERE id=?""",
        (v["title"], v["stream"], v["stage"], v["research_question"], v["keywords"], v["theory"], v["method"], v["evidence_status"], v["contribution"], now_iso(), project_id),
    )
    conn.commit()
    return one(conn, "SELECT * FROM projects WHERE id=?", (project_id,))

@app.delete("/api/projects/{project_id}")
def delete_project(project_id: int, user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    conn.execute("DELETE FROM projects WHERE id=? AND user_id=?", (project_id, user["id"]))
    conn.commit()
    return {"ok": True}

@app.get("/api/opportunities")
def list_opportunities(project_id: Optional[int] = None, user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    opps = all_rows(conn, "SELECT * FROM opportunities WHERE owner_user_id IS NULL OR owner_user_id=? ORDER BY deadline IS NULL,deadline", (user["id"],))
    project = None
    if project_id:
        project = one(conn, "SELECT * FROM projects WHERE id=? AND user_id=?", (project_id, user["id"]))
        if not project:
            raise HTTPException(404, "Project not found")
    shorts = {x["opportunity_id"]: x["project_id"] for x in all_rows(conn, "SELECT * FROM shortlists WHERE user_id=?", (user["id"],))}
    reviews = {x["opportunity_id"]: x for x in all_rows(conn,"SELECT * FROM opportunity_deadline_reviews WHERE user_id=?",(user["id"],))}
    out = []
    for opp in opps:
        item = apply_user_deadline_review(opp,reviews.get(opp["id"]))
        item["fit"] = fit_opportunity(project, item) if project else None
        item["shortlisted"] = opp["id"] in shorts
        item["shortlist_project_id"] = shorts.get(opp["id"])
        out.append(item)
    if project:
        out.sort(key=lambda x: x["fit"]["score"], reverse=True)
    return out

@app.post("/api/opportunities")
def add_opportunity(body: OpportunityIn, user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    v = body.model_dump()
    now = now_iso()
    cur = conn.execute(
        """INSERT INTO opportunities(owner_user_id,title,venue,publisher,opportunity_type,status,opens_on,deadline,requirement,keywords,methods,official_url,source_type,source_label,verification_status,verification_note,discovered_by,created_at,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'unverified','User added. Verify the official URL before acting.','manual',?,?)""",
        (user["id"], v["title"], v["venue"], v["publisher"], v["opportunity_type"], v["status"], v["opens_on"].isoformat() if v["opens_on"] else None, v["deadline"].isoformat() if v["deadline"] else None, v["requirement"], v["keywords"], v["methods"], v["official_url"], v["source_type"], v["source_label"], now, now),
    )
    conn.commit()
    return one(conn, "SELECT * FROM opportunities WHERE id=?", (cur.lastrowid,))

@app.post("/api/opportunities/{opportunity_id}/verify")
async def verify_one(opportunity_id: int, user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    opp = one(conn, "SELECT * FROM opportunities WHERE id=? AND owner_user_id=?", (opportunity_id, user["id"]))
    if not opp:
        if one(conn, "SELECT id FROM opportunities WHERE id=? AND owner_user_id IS NULL", (opportunity_id,)):
            raise HTTPException(403, "Shared sources are refreshed by the scheduled verifier")
        raise HTTPException(404, "Opportunity not found")
    return await verify_opportunity(conn, opp, actor_user_id=user["id"])

@app.post("/api/opportunities/verify-all")
async def verify_everything(user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    return await verify_all(conn,user["id"])

@app.post("/api/radar/discover")
async def discover(body: DiscoverIn, user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    project = one(conn, "SELECT * FROM projects WHERE id=? AND user_id=?", (body.project_id, user["id"]))
    if not project:
        raise HTTPException(404, "Project not found")
    started = now_iso()
    cur = conn.execute("INSERT INTO agent_runs(user_id,agent,status,summary,detail,started_at) VALUES(?,'CFP Discovery','running',?,'',?)", (user["id"], f"Discovering {body.kind} opportunities for {project['title']}", started))
    run_id = cur.lastrowid
    conn.commit()
    try:
        rows = await discover_web_candidates(conn, project, body.kind, body.count)
        conn.execute("UPDATE agent_runs SET status='completed',summary=?,finished_at=? WHERE id=?", (f"Discovered {len(rows)} unverified candidates", now_iso(), run_id))
        conn.commit()
        return rows
    except Exception as e:
        conn.execute("UPDATE agent_runs SET status='error',summary=?,finished_at=? WHERE id=?", (str(e), now_iso(), run_id))
        conn.commit()
        raise HTTPException(503, str(e))

@app.post("/api/shortlist/{opportunity_id}/{project_id}")
def shortlist(opportunity_id: int, project_id: int, user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    if not one(conn, "SELECT id FROM projects WHERE id=? AND user_id=?", (project_id, user["id"])) or not one(conn, "SELECT id FROM opportunities WHERE id=? AND (owner_user_id IS NULL OR owner_user_id=?)", (opportunity_id, user["id"])):
        raise HTTPException(404, "Project or opportunity not found")
    row = one(conn, "SELECT id FROM shortlists WHERE user_id=? AND opportunity_id=?", (user["id"], opportunity_id))
    if row:
        conn.execute("UPDATE shortlists SET project_id=? WHERE id=?", (project_id, row["id"]))
    else:
        conn.execute("INSERT INTO shortlists(user_id,opportunity_id,project_id,created_at) VALUES(?,?,?,?)", (user["id"], opportunity_id, project_id, now_iso()))
    conn.commit()
    return {"ok": True}

@app.delete("/api/shortlist/{opportunity_id}")
def unshortlist(opportunity_id: int, user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    conn.execute("DELETE FROM shortlists WHERE user_id=? AND opportunity_id=?", (user["id"], opportunity_id))
    conn.commit()
    return {"ok": True}

@app.get("/api/shortlist")
def get_shortlist(user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    out = []
    reviews = {
        row["opportunity_id"]: row
        for row in all_rows(conn, "SELECT * FROM opportunity_deadline_reviews WHERE user_id=?", (user["id"],))
    }
    for s in all_rows(conn, "SELECT * FROM shortlists WHERE user_id=?", (user["id"],)):
        opp = one(conn, "SELECT * FROM opportunities WHERE id=?", (s["opportunity_id"],))
        project = one(conn, "SELECT * FROM projects WHERE id=?", (s["project_id"],))
        if opp and project:
            effective_opp=apply_user_deadline_review(opp,reviews.get(opp["id"]))
            out.append({"shortlist": s, "opportunity": effective_opp, "project": project, "fit": fit_opportunity(project, effective_opp)})
    return out

@app.post("/api/submission/abstract")
async def abstract(body: AbstractIn, user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    project = one(conn, "SELECT * FROM projects WHERE id=? AND user_id=?", (body.project_id, user["id"]))
    opp = one(conn, "SELECT * FROM opportunities WHERE id=? AND (owner_user_id IS NULL OR owner_user_id=?)", (body.opportunity_id, user["id"]))
    if not project or not opp:
        raise HTTPException(404, "Project or opportunity not found")
    review=one(conn,"SELECT * FROM opportunity_deadline_reviews WHERE user_id=? AND opportunity_id=?",(user["id"],opp["id"]))
    opp=apply_user_deadline_review(opp,review)
    return await generate_abstract(project, opp, body.use_llm)

@app.get("/api/submission/plan/{project_id}/{opportunity_id}")
def plan(project_id: int, opportunity_id: int, user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    project = one(conn, "SELECT * FROM projects WHERE id=? AND user_id=?", (project_id, user["id"]))
    opp = one(conn, "SELECT * FROM opportunities WHERE id=? AND (owner_user_id IS NULL OR owner_user_id=?)", (opportunity_id, user["id"]))
    if not project or not opp:
        raise HTTPException(404, "Project or opportunity not found")
    review=one(conn,"SELECT * FROM opportunity_deadline_reviews WHERE user_id=? AND opportunity_id=?",(user["id"],opp["id"]))
    opp=apply_user_deadline_review(opp,review)
    if not opp.get("deadline"):
        return {"deadline": None, "warning": "No verified deadline stored. Re-check the official CFP first.", "steps": []}
    deadline = date.fromisoformat(opp["deadline"])
    if deadline < date.today():
        return {"deadline": opp["deadline"], "warning": "Stored deadline has passed.", "steps": []}
    offsets = [("Final submission",0),("Compliance and reference audit",-3),("Supervisor/co-author sign-off",-10),("Complete venue-specific draft",-21),("Complete core analysis or argument",-35),("Lock contribution and scope",-50)]
    return {"deadline": opp["deadline"], "verification_status": opp["verification_status"], "steps": [{"task": name, "due": (deadline + timedelta(days=offset)).isoformat()} for name, offset in offsets]}

@app.get("/api/scholar/search")
async def scholar_search(q: str, provider: str = "crossref", user: dict = Depends(get_current_user)):
    if not q.strip():
        raise HTTPException(400, "Query required")
    try:
        if provider == "crossref":
            return await search_crossref(q)
        if provider == "openalex":
            return await search_openalex(q)
        if provider == "semantic_scholar":
            return await search_semantic_scholar(q)
        raise HTTPException(400, "Unknown provider")
    except ProviderError as e:
        raise HTTPException(503, e.as_dict())
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(502,"Scholarly provider response could not be normalized")

@app.get("/api/journal-radar")
async def journals(q: str, user: dict = Depends(get_current_user)):
    try:
        return await journal_radar(q)
    except ProviderError as e:
        raise HTTPException(503,e.as_dict())
    except Exception:
        raise HTTPException(502,"Crossref journal metadata could not be normalized")

@app.get("/api/agent-runs")
def agent_runs(user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    return all_rows(conn, "SELECT * FROM agent_runs WHERE user_id IS NULL OR user_id=? ORDER BY started_at DESC LIMIT 30", (user["id"],))

@app.get("/api/notifications")
def notifications(user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    return all_rows(conn, "SELECT *,CASE WHEN read=1 THEN 1 ELSE 0 END AS read FROM notifications WHERE user_id=? ORDER BY created_at DESC LIMIT 50", (user["id"],))

@app.post("/api/notifications/{notification_id}/read")
def read_notification(notification_id: int, user: dict = Depends(get_current_user), conn: sqlite3.Connection = Depends(get_conn)):
    conn.execute("UPDATE notifications SET read=1 WHERE id=? AND user_id=?", (notification_id, user["id"]))
    conn.commit()
    return {"ok": True}

static_dir = Path(__file__).parent / "static"
app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")
