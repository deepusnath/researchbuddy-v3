import sqlite3
from pathlib import Path
from app.db import PostgresConnection, database_backend, init_db, one, postgres_schema

def test_backend_detection_and_postgres_schema_translation():
    assert database_backend("sqlite:///./x.db")=="sqlite"
    assert database_backend("postgres://u:p@example/db")=="postgresql"
    schema=postgres_schema()
    assert "PRAGMA" not in schema
    assert "AUTOINCREMENT" not in schema
    assert "BIGSERIAL PRIMARY KEY" in schema

def test_versioned_sqlite_migration_is_idempotent(tmp_path):
    url=f"sqlite:///{tmp_path/'migration.db'}"
    init_db(url);init_db(url)
    conn=sqlite3.connect(tmp_path/'migration.db');conn.row_factory=sqlite3.Row
    assert one(conn,"SELECT MAX(version) AS version FROM schema_migrations")["version"]==4
    assert one(conn,"SELECT COUNT(*) AS count FROM literature_sources")["count"]==0
    assert one(conn,"SELECT name FROM sqlite_master WHERE type='table' AND name='literature_items'")
    assert one(conn,"SELECT name FROM sqlite_master WHERE type='table' AND name='auth_attempts'")
    assert one(conn,"SELECT name FROM pragma_table_info('opportunities') WHERE name='deadline_candidate'")
    assert one(conn,"SELECT name FROM pragma_table_info('verification_history') WHERE name='redirect_chain'")
    assert one(conn,"SELECT name FROM pragma_table_info('verification_history') WHERE name='user_id'")
    assert one(conn,"SELECT name FROM sqlite_master WHERE type='table' AND name='opportunity_deadline_reviews'")
    assert one(conn,"SELECT name FROM pragma_table_info('opportunity_deadline_reviews') WHERE name='source_hash'")
    assert one(conn,"SELECT name FROM sqlite_master WHERE type='index' AND name='idx_verification_history_opportunity_id'")

def test_sqlite_migration_three_to_four_preserves_existing_opportunity(tmp_path):
    path=tmp_path/'v3.db';conn=sqlite3.connect(path)
    conn.executescript("""
    CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY,applied_at TEXT NOT NULL);
    INSERT INTO schema_migrations VALUES(3,'now');
    CREATE TABLE opportunities(id INTEGER PRIMARY KEY,title TEXT NOT NULL,deadline TEXT,official_url TEXT NOT NULL,verification_status TEXT NOT NULL DEFAULT 'seeded');
    CREATE TABLE verification_history(id INTEGER PRIMARY KEY,opportunity_id INTEGER NOT NULL,checked_at TEXT NOT NULL,status TEXT NOT NULL,content_hash TEXT NOT NULL DEFAULT '',deadline_present INTEGER,http_status INTEGER,note TEXT NOT NULL DEFAULT '');
    CREATE TABLE calendar_events(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL,opportunity_id INTEGER,event_type TEXT NOT NULL);
    INSERT INTO opportunities(id,title,deadline,official_url,verification_status) VALUES(1,'Preserved call','2026-10-07','https://example.org/cfp','verified');
    """);conn.commit();conn.close()
    init_db(f"sqlite:///{path}")
    conn=sqlite3.connect(path);conn.row_factory=sqlite3.Row
    row=one(conn,"SELECT title,deadline,deadline_review_state,source_classification FROM opportunities WHERE id=1")
    assert row=={"title":"Preserved call","deadline":"2026-10-07","deadline_review_state":"none","source_classification":"unknown"}
    assert one(conn,"SELECT MAX(version) AS version FROM schema_migrations")["version"]==4
    assert one(conn,"SELECT name FROM sqlite_master WHERE type='index' AND name='idx_verification_history_opportunity_id'")

class FakeCursor:
    rowcount=1
    def fetchone(self):return {"id":42}

class FakeRaw:
    def __init__(self):self.calls=[]
    def execute(self,sql,params=()):self.calls.append((sql,params));return FakeCursor()

def test_postgres_adapter_translates_parameters_and_insert_ids():
    raw=FakeRaw();conn=PostgresConnection(raw)
    result=conn.execute("INSERT INTO users(name,email,password_hash,created_at) VALUES(?,?,?,?)",("R","r@x","h","now"))
    assert result.lastrowid==42
    assert "%s" in raw.calls[0][0] and "RETURNING id" in raw.calls[0][0]

def test_postgres_adapter_translates_insert_or_ignore():
    raw=FakeRaw();conn=PostgresConnection(raw)
    conn.execute("INSERT OR IGNORE INTO graph_edges(user_id,source_node_id,target_node_id,relation,evidence,created_at) VALUES(?,?,?,?,?,?)",(1,2,3,"r","e","now"))
    assert "INSERT OR IGNORE" not in raw.calls[0][0]
    assert "ON CONFLICT DO NOTHING RETURNING id" in raw.calls[0][0]
