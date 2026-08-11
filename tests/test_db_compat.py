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
    assert one(conn,"SELECT MAX(version) AS version FROM schema_migrations")["version"]==3
    assert one(conn,"SELECT COUNT(*) AS count FROM literature_sources")["count"]==0
    assert one(conn,"SELECT name FROM sqlite_master WHERE type='table' AND name='literature_items'")
    assert one(conn,"SELECT name FROM sqlite_master WHERE type='table' AND name='auth_attempts'")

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
