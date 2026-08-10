from __future__ import annotations
import sqlite3
from pathlib import Path
from .config import settings


def _db_path() -> str:
    url = settings.database_url
    if not url.startswith("sqlite:///"):
        raise RuntimeError("V2 local edition currently supports SQLite DATABASE_URL values only")
    path = url.replace("sqlite:///", "", 1)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    return path

DB_PATH = _db_path()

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
  verification_note TEXT NOT NULL DEFAULT '', discovered_by TEXT NOT NULL DEFAULT 'seed', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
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
  publication_year INTEGER NULL, citation_count INTEGER NOT NULL DEFAULT 0, item_type TEXT NOT NULL DEFAULT '',
  url TEXT NOT NULL DEFAULT '', tags TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
  evidence_status TEXT NOT NULL DEFAULT 'metadata_only', source_payload TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE SET NULL,
  UNIQUE(user_id, provider, external_id)
);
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
  status TEXT NOT NULL, content_hash TEXT NOT NULL DEFAULT '', deadline_present INTEGER NULL,
  http_status INTEGER NULL, note TEXT NOT NULL DEFAULT '',
  FOREIGN KEY(opportunity_id) REFERENCES opportunities(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS researcher_briefs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, cadence TEXT NOT NULL,
  period_start TEXT NOT NULL, content TEXT NOT NULL, generated_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
  UNIQUE(user_id,cadence,period_start)
);
"""

def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn

def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        conn.commit()

def get_conn():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()

def one(conn: sqlite3.Connection, sql: str, params=()):
    row = conn.execute(sql, params).fetchone()
    return dict(row) if row else None

def all_rows(conn: sqlite3.Connection, sql: str, params=()):
    return [dict(r) for r in conn.execute(sql, params).fetchall()]
