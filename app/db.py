from __future__ import annotations
import re, sqlite3
from pathlib import Path
from typing import Any
from .config import settings

def database_backend(url: str | None = None) -> str:
    value=url or settings.database_url
    if value.startswith("sqlite:///"): return "sqlite"
    if value.startswith(("postgresql://","postgres://")): return "postgresql"
    raise RuntimeError("DATABASE_URL must use sqlite:/// or postgresql://")

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  email TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  token_hash TEXT NOT NULL UNIQUE,
  expires_at TEXT NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS research_profiles (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL UNIQUE,
  institution TEXT NOT NULL DEFAULT '', role TEXT NOT NULL DEFAULT '', orcid TEXT NOT NULL DEFAULT '',
  streams TEXT NOT NULL DEFAULT '', theories TEXT NOT NULL DEFAULT '', methods TEXT NOT NULL DEFAULT '',
  goals TEXT NOT NULL DEFAULT '', venue_preferences TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS projects (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL, title TEXT NOT NULL, stream TEXT NOT NULL DEFAULT '', stage TEXT NOT NULL DEFAULT 'Idea',
  research_question TEXT NOT NULL DEFAULT '', keywords TEXT NOT NULL DEFAULT '', theory TEXT NOT NULL DEFAULT '',
  method TEXT NOT NULL DEFAULT '', evidence_status TEXT NOT NULL DEFAULT 'proposed', contribution TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS opportunities (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  owner_user_id INTEGER NULL,
  title TEXT NOT NULL, venue TEXT NOT NULL, publisher TEXT NOT NULL DEFAULT '', opportunity_type TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open', opens_on TEXT NULL, deadline TEXT NULL,
  requirement TEXT NOT NULL DEFAULT '', keywords TEXT NOT NULL DEFAULT '', methods TEXT NOT NULL DEFAULT '',
  official_url TEXT NOT NULL, source_type TEXT NOT NULL DEFAULT 'Official source', source_label TEXT NOT NULL DEFAULT '',
  source_hash TEXT NOT NULL DEFAULT '', last_verified_at TEXT NULL, verification_status TEXT NOT NULL DEFAULT 'seeded',
  verification_note TEXT NOT NULL DEFAULT '', source_classification TEXT NOT NULL DEFAULT 'unknown',
  verification_final_url TEXT NOT NULL DEFAULT '', deadline_candidate TEXT NULL,
  deadline_candidate_confidence REAL NULL, deadline_candidate_evidence TEXT NOT NULL DEFAULT '',
  deadline_review_state TEXT NOT NULL DEFAULT 'none',
  discovered_by TEXT NOT NULL DEFAULT 'seed', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  FOREIGN KEY(owner_user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_global_opp_url ON opportunities(official_url) WHERE owner_user_id IS NULL;
CREATE TABLE IF NOT EXISTS shortlists (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL, opportunity_id INTEGER NOT NULL, project_id INTEGER NOT NULL, created_at TEXT NOT NULL,
  UNIQUE(user_id, opportunity_id),
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
  FOREIGN KEY(opportunity_id) REFERENCES opportunities(id) ON DELETE CASCADE,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS agent_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NULL, agent TEXT NOT NULL, status TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '', started_at TEXT NOT NULL, finished_at TEXT NULL,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL,
  message TEXT NOT NULL, read INTEGER NOT NULL DEFAULT 0, related_opportunity_id INTEGER NULL, created_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS literature_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, project_id INTEGER NULL,
  provider TEXT NOT NULL DEFAULT 'manual', external_id TEXT NOT NULL DEFAULT '', doi TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL, authors TEXT NOT NULL DEFAULT '', abstract TEXT NOT NULL DEFAULT '', venue TEXT NOT NULL DEFAULT '',
  publication_year INTEGER NULL, citation_count INTEGER NULL, item_type TEXT NOT NULL DEFAULT '',
  url TEXT NOT NULL DEFAULT '', tags TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
  evidence_status TEXT NOT NULL DEFAULT 'metadata_only', source_payload TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE SET NULL,
  UNIQUE(user_id, provider, external_id)
);
CREATE TABLE IF NOT EXISTS literature_sources (
  id INTEGER PRIMARY KEY AUTOINCREMENT, literature_item_id INTEGER NOT NULL,
  provider TEXT NOT NULL, external_id TEXT NOT NULL DEFAULT '', doi TEXT NOT NULL DEFAULT '',
  raw_payload TEXT NOT NULL DEFAULT '{}', retrieved_at TEXT NOT NULL,
  FOREIGN KEY(literature_item_id) REFERENCES literature_items(id) ON DELETE CASCADE,
  UNIQUE(literature_item_id,provider,external_id)
);
CREATE INDEX IF NOT EXISTS idx_literature_sources_identity ON literature_sources(provider,external_id);
CREATE TABLE IF NOT EXISTS graph_nodes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, node_type TEXT NOT NULL, key TEXT NOT NULL,
  label TEXT NOT NULL, metadata TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE, UNIQUE(user_id,node_type,key)
);
CREATE TABLE IF NOT EXISTS graph_edges (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, source_node_id INTEGER NOT NULL,
  target_node_id INTEGER NOT NULL, relation TEXT NOT NULL, evidence TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
  FOREIGN KEY(source_node_id) REFERENCES graph_nodes(id) ON DELETE CASCADE,
  FOREIGN KEY(target_node_id) REFERENCES graph_nodes(id) ON DELETE CASCADE,
  UNIQUE(user_id,source_node_id,target_node_id,relation)
);
CREATE TABLE IF NOT EXISTS calendar_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, project_id INTEGER NULL, opportunity_id INTEGER NULL,
  title TEXT NOT NULL, event_type TEXT NOT NULL DEFAULT 'research', due_on TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
  source TEXT NOT NULL DEFAULT 'manual', notes TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
  FOREIGN KEY(opportunity_id) REFERENCES opportunities(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS verification_history (
  id INTEGER PRIMARY KEY AUTOINCREMENT, opportunity_id INTEGER NOT NULL, checked_at TEXT NOT NULL,
  user_id INTEGER NULL,
  status TEXT NOT NULL, content_hash TEXT NOT NULL DEFAULT '', deadline_present INTEGER NULL,
  http_status INTEGER NULL, note TEXT NOT NULL DEFAULT '', requested_url TEXT NOT NULL DEFAULT '',
  final_url TEXT NOT NULL DEFAULT '', initial_domain TEXT NOT NULL DEFAULT '', final_domain TEXT NOT NULL DEFAULT '',
  domain_changed INTEGER NOT NULL DEFAULT 0, redirect_chain TEXT NOT NULL DEFAULT '[]',
  content_type TEXT NOT NULL DEFAULT '', content_length INTEGER NULL, etag TEXT NOT NULL DEFAULT '',
  last_modified TEXT NOT NULL DEFAULT '', source_classification TEXT NOT NULL DEFAULT 'unknown',
  deadline_candidates TEXT NOT NULL DEFAULT '[]', extraction_evidence TEXT NOT NULL DEFAULT '[]',
  extraction_confidence REAL NULL, review_state TEXT NOT NULL DEFAULT 'none', error_code TEXT NOT NULL DEFAULT '',
  FOREIGN KEY(opportunity_id) REFERENCES opportunities(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_verification_history_opportunity_id ON verification_history(opportunity_id,id DESC);
CREATE TABLE IF NOT EXISTS opportunity_deadline_reviews (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, opportunity_id INTEGER NOT NULL,
  candidate_deadline TEXT NOT NULL, action TEXT NOT NULL, evidence TEXT NOT NULL DEFAULT '',
  confidence REAL NULL, source_hash TEXT NOT NULL DEFAULT '', final_url TEXT NOT NULL DEFAULT '',
  source_classification TEXT NOT NULL DEFAULT 'unknown', reviewed_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
  FOREIGN KEY(opportunity_id) REFERENCES opportunities(id) ON DELETE CASCADE,
  UNIQUE(user_id,opportunity_id)
);
CREATE INDEX IF NOT EXISTS idx_calendar_user_opportunity_type ON calendar_events(user_id,opportunity_id,event_type);
CREATE TABLE IF NOT EXISTS researcher_briefs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, cadence TEXT NOT NULL,
  period_start TEXT NOT NULL, content TEXT NOT NULL, generated_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
  UNIQUE(user_id,cadence,period_start)
);
"""

def postgres_schema() -> str:
    return re.sub(r"^PRAGMA .*?;$", "", SCHEMA, flags=re.M).replace("INTEGER PRIMARY KEY AUTOINCREMENT","BIGSERIAL PRIMARY KEY")

AUTH_ATTEMPTS_SCHEMA="""
CREATE TABLE IF NOT EXISTS auth_attempts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, identity_hash TEXT NOT NULL,
  attempted_at TEXT NOT NULL, success INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_auth_attempt_identity_time ON auth_attempts(identity_hash,attempted_at);
"""

LITERATURE_SOURCES_SCHEMA="""
CREATE TABLE IF NOT EXISTS literature_sources (
  id INTEGER PRIMARY KEY AUTOINCREMENT, literature_item_id INTEGER NOT NULL,
  provider TEXT NOT NULL, external_id TEXT NOT NULL DEFAULT '', doi TEXT NOT NULL DEFAULT '',
  raw_payload TEXT NOT NULL DEFAULT '{}', retrieved_at TEXT NOT NULL,
  FOREIGN KEY(literature_item_id) REFERENCES literature_items(id) ON DELETE CASCADE,
  UNIQUE(literature_item_id,provider,external_id)
);
CREATE INDEX IF NOT EXISTS idx_literature_sources_identity ON literature_sources(provider,external_id);
INSERT OR IGNORE INTO literature_sources(literature_item_id,provider,external_id,doi,raw_payload,retrieved_at)
SELECT id,provider,external_id,doi,source_payload,updated_at FROM literature_items;
"""

SQLITE_LITERATURE_MIGRATION="""
PRAGMA foreign_keys=OFF;
BEGIN IMMEDIATE;
DROP TABLE IF EXISTS literature_items_v3;
CREATE TABLE literature_items_v3 (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, project_id INTEGER NULL,
  provider TEXT NOT NULL DEFAULT 'manual', external_id TEXT NOT NULL DEFAULT '', doi TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL, authors TEXT NOT NULL DEFAULT '', abstract TEXT NOT NULL DEFAULT '', venue TEXT NOT NULL DEFAULT '',
  publication_year INTEGER NULL, citation_count INTEGER NULL, item_type TEXT NOT NULL DEFAULT '',
  url TEXT NOT NULL DEFAULT '', tags TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
  evidence_status TEXT NOT NULL DEFAULT 'metadata_only', source_payload TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE SET NULL,
  UNIQUE(user_id, provider, external_id)
);
INSERT INTO literature_items_v3 SELECT * FROM literature_items;
DROP TABLE literature_items;
ALTER TABLE literature_items_v3 RENAME TO literature_items;
COMMIT;
PRAGMA foreign_keys=ON;
"""

VERIFICATION_COLUMNS = {
    "opportunities": {
        "source_classification": "TEXT NOT NULL DEFAULT 'unknown'",
        "verification_final_url": "TEXT NOT NULL DEFAULT ''",
        "deadline_candidate": "TEXT NULL",
        "deadline_candidate_confidence": "REAL NULL",
        "deadline_candidate_evidence": "TEXT NOT NULL DEFAULT ''",
        "deadline_review_state": "TEXT NOT NULL DEFAULT 'none'",
    },
    "verification_history": {
        "user_id": "INTEGER NULL",
        "requested_url": "TEXT NOT NULL DEFAULT ''",
        "final_url": "TEXT NOT NULL DEFAULT ''",
        "initial_domain": "TEXT NOT NULL DEFAULT ''",
        "final_domain": "TEXT NOT NULL DEFAULT ''",
        "domain_changed": "INTEGER NOT NULL DEFAULT 0",
        "redirect_chain": "TEXT NOT NULL DEFAULT '[]'",
        "content_type": "TEXT NOT NULL DEFAULT ''",
        "content_length": "INTEGER NULL",
        "etag": "TEXT NOT NULL DEFAULT ''",
        "last_modified": "TEXT NOT NULL DEFAULT ''",
        "source_classification": "TEXT NOT NULL DEFAULT 'unknown'",
        "deadline_candidates": "TEXT NOT NULL DEFAULT '[]'",
        "extraction_evidence": "TEXT NOT NULL DEFAULT '[]'",
        "extraction_confidence": "REAL NULL",
        "review_state": "TEXT NOT NULL DEFAULT 'none'",
        "error_code": "TEXT NOT NULL DEFAULT ''",
    },
}

DEADLINE_REVIEWS_SCHEMA = """
CREATE TABLE IF NOT EXISTS opportunity_deadline_reviews (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, opportunity_id INTEGER NOT NULL,
  candidate_deadline TEXT NOT NULL, action TEXT NOT NULL, evidence TEXT NOT NULL DEFAULT '',
  confidence REAL NULL, source_hash TEXT NOT NULL DEFAULT '', final_url TEXT NOT NULL DEFAULT '',
  source_classification TEXT NOT NULL DEFAULT 'unknown', reviewed_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
  FOREIGN KEY(opportunity_id) REFERENCES opportunities(id) ON DELETE CASCADE,
  UNIQUE(user_id,opportunity_id)
);
CREATE INDEX IF NOT EXISTS idx_verification_history_opportunity_id ON verification_history(opportunity_id,id DESC);
CREATE INDEX IF NOT EXISTS idx_calendar_user_opportunity_type ON calendar_events(user_id,opportunity_id,event_type);
"""

def _ensure_verification_columns(conn, backend: str) -> None:
    for table, columns in VERIFICATION_COLUMNS.items():
        if backend == "sqlite":
            existing = {row["name"] for row in all_rows(conn, f"PRAGMA table_info({table})")}
        else:
            existing = {
                row["column_name"]
                for row in all_rows(
                    conn,
                    "SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=?",
                    (table,),
                )
            }
        missing = [(name, definition) for name, definition in columns.items() if name not in existing]
        if backend == "postgres" and missing:
            additions = ", ".join(f"ADD COLUMN {name} {definition}" for name, definition in missing)
            conn.execute(f"ALTER TABLE {table} {additions}")
        else:
            for name, definition in missing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
    review_schema = DEADLINE_REVIEWS_SCHEMA if backend == "sqlite" else DEADLINE_REVIEWS_SCHEMA.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")
    conn.executescript(review_schema)

class InsertResult:
    def __init__(self,lastrowid=None,rowcount=0):self.lastrowid=lastrowid;self.rowcount=rowcount

class PostgresConnection:
    """Small DB-API bridge that keeps existing parameterized queries portable."""
    def __init__(self,raw):self.raw=raw
    @staticmethod
    def _sql(sql:str)->str:
        statement=sql.replace("?","%s")
        if re.match(r"\s*INSERT\s+OR\s+IGNORE",statement,re.I):
            statement=re.sub(r"INSERT\s+OR\s+IGNORE","INSERT",statement,count=1,flags=re.I)+" ON CONFLICT DO NOTHING"
        return statement
    def execute(self,sql:str,params=()):
        statement=self._sql(sql)
        is_insert=bool(re.match(r"\s*INSERT\s+",statement,re.I))
        if is_insert and "RETURNING" not in statement.upper() and "schema_migrations" not in statement.lower(): statement+=" RETURNING id"
        cur=self.raw.execute(statement,params)
        if is_insert and "RETURNING" in statement.upper():
            row=cur.fetchone()
            value=(row.get("id") if isinstance(row,dict) else row[0]) if row else None
            return InsertResult(value,cur.rowcount)
        return cur
    def executescript(self,script:str):
        for statement in script.split(";"):
            if statement.strip():self.raw.execute(statement)
    def commit(self):return self.raw.commit()
    def rollback(self):return self.raw.rollback()
    def close(self):return self.raw.close()
    def __enter__(self):return self
    def __exit__(self,kind,value,tb):
        if kind:self.rollback()
        else:self.commit()
        self.close()

def connect(url: str | None = None):
    value=url or settings.database_url
    if database_backend(value)=="sqlite":
        path=value.replace("sqlite:///", "", 1)
        Path(path).parent.mkdir(parents=True,exist_ok=True)
        conn=sqlite3.connect(path,check_same_thread=False)
        conn.row_factory=sqlite3.Row;conn.execute("PRAGMA foreign_keys=ON")
        return conn
    import psycopg
    from psycopg.rows import dict_row
    normalized="postgresql://"+value.split("://",1)[1]
    return PostgresConnection(psycopg.connect(normalized,row_factory=dict_row))

def init_db(url: str | None = None) -> None:
    with connect(url) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
        current=one(conn,"SELECT MAX(version) AS version FROM schema_migrations")
        version=int((current or {}).get("version") or 0);backend=database_backend(url)
        source_migration=SQLITE_LITERATURE_MIGRATION+LITERATURE_SOURCES_SCHEMA if backend=="sqlite" else "ALTER TABLE literature_items ALTER COLUMN citation_count DROP NOT NULL; ALTER TABLE literature_items ALTER COLUMN citation_count DROP DEFAULT;"+LITERATURE_SOURCES_SCHEMA.replace("INTEGER PRIMARY KEY AUTOINCREMENT","BIGSERIAL PRIMARY KEY").replace("INSERT OR IGNORE INTO","INSERT INTO").replace("SELECT id,provider,external_id,doi,source_payload,updated_at FROM literature_items;","SELECT id,provider,external_id,doi,source_payload,updated_at FROM literature_items ON CONFLICT DO NOTHING;")
        migrations=[(1,SCHEMA if backend=="sqlite" else postgres_schema()),(2,AUTH_ATTEMPTS_SCHEMA if backend=="sqlite" else AUTH_ATTEMPTS_SCHEMA.replace("INTEGER PRIMARY KEY AUTOINCREMENT","BIGSERIAL PRIMARY KEY")),(3,source_migration),(4,None)]
        for target,script in migrations:
            if version>=target:continue
            if target==4:_ensure_verification_columns(conn,backend)
            elif script:conn.executescript(script)
            conn.execute("INSERT INTO schema_migrations(version,applied_at) VALUES(?,datetime('now'))" if backend=="sqlite" else "INSERT INTO schema_migrations(version,applied_at) VALUES(?,CURRENT_TIMESTAMP::text)",(target,))
            version=target
            conn.commit()

def get_conn():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()

def one(conn: Any, sql: str, params=()):
    row = conn.execute(sql, params).fetchone()
    return dict(row) if row else None

def all_rows(conn: Any, sql: str, params=()):
    return [dict(r) for r in conn.execute(sql, params).fetchall()]
