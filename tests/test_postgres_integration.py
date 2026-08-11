import os
from uuid import uuid4
import pytest
import psycopg
from psycopg import sql
from app.auth import now_iso
from app.db import connect, init_db, one
from app.services.intelligence import portfolio_strategy, rebuild_graph
from app.services.library import save_item
from app.services.verifier import review_deadline_candidate

URL=os.getenv("TEST_DATABASE_URL","")
pytestmark=pytest.mark.skipif(not URL,reason="TEST_DATABASE_URL is required")

def test_postgres_migrations_and_core_research_flow():
    init_db(URL);init_db(URL)
    suffix=uuid4().hex;now=now_iso()
    with connect(URL) as conn:
        uid=conn.execute("INSERT INTO users(name,email,password_hash,created_at) VALUES(?,?,?,?)",("CI Researcher",f"ci-{suffix}@example.invalid","test-only",now)).lastrowid
        conn.execute("INSERT INTO research_profiles(user_id,updated_at) VALUES(?,?)",(uid,now))
        pid=conn.execute("INSERT INTO projects(user_id,title,keywords,theory,method,evidence_status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",(uid,"CI grounded project","autonomy; AI","Self-Determination Theory","systematic review","conceptual",now,now)).lastrowid
        conn.commit()
        work=save_item(conn,uid,{"provider":"Crossref","id":f"ci-{suffix}","title":"CI provenance record","venue":"Test Journal"},pid)
        graph=rebuild_graph(conn,uid);strategy=portfolio_strategy(conn,uid)
        oid=conn.execute("""INSERT INTO opportunities(owner_user_id,title,venue,opportunity_type,official_url,deadline_candidate,
            source_hash,verification_final_url,source_classification,verification_status,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,'verified',?,?)""",(uid,"CI call","Test venue","Conference","https://example.org/cfp","2026-10-07","ci-hash","https://example.org/cfp","official",now,now)).lastrowid
        reviewed=review_deadline_candidate(conn,uid,oid,"2026-10-07","accept")
        assert work["evidence_status"]=="metadata_only"
        assert graph["nodes"]>=5 and graph["edges"]>=4
        assert strategy["priorities"][0]["linked_works"]==1
        assert reviewed["deadline"]=="2026-10-07" and reviewed["deadline_review_state"]=="accepted"
        assert one(conn,"SELECT MAX(version) AS version FROM schema_migrations")["version"]==4
        assert one(conn,"SELECT deadline_review_state,source_classification FROM opportunities WHERE id=?",(oid,))=={"deadline_review_state":"none","source_classification":"official"}
        assert one(conn,"SELECT COUNT(*) AS count FROM opportunity_deadline_reviews WHERE user_id=?",(uid,))["count"]==1
        conn.execute("DELETE FROM users WHERE id=?",(uid,));conn.commit()

def test_postgres_migration_three_to_four_preserves_existing_data():
    database=f"rb_v3_{uuid4().hex[:12]}";legacy_url=URL.rsplit("/",1)[0]+f"/{database}"
    with psycopg.connect(URL,autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
    try:
        with psycopg.connect(legacy_url,autocommit=True) as raw:
            raw.execute("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY,applied_at TEXT NOT NULL)")
            raw.execute("INSERT INTO schema_migrations VALUES(3,'now')")
            raw.execute("CREATE TABLE users(id BIGSERIAL PRIMARY KEY)")
            raw.execute("CREATE TABLE opportunities(id BIGSERIAL PRIMARY KEY,title TEXT NOT NULL,deadline TEXT,official_url TEXT NOT NULL,verification_status TEXT NOT NULL DEFAULT 'seeded')")
            raw.execute("CREATE TABLE verification_history(id BIGSERIAL PRIMARY KEY,opportunity_id BIGINT NOT NULL,checked_at TEXT NOT NULL,status TEXT NOT NULL,content_hash TEXT NOT NULL DEFAULT '',deadline_present INTEGER,http_status INTEGER,note TEXT NOT NULL DEFAULT '')")
            raw.execute("CREATE TABLE calendar_events(id BIGSERIAL PRIMARY KEY,user_id BIGINT NOT NULL,opportunity_id BIGINT,event_type TEXT NOT NULL)")
            raw.execute("INSERT INTO opportunities(title,deadline,official_url,verification_status) VALUES('Preserved call','2026-10-07','https://example.org/cfp','verified')")
        init_db(legacy_url);init_db(legacy_url)
        with connect(legacy_url) as conn:
            assert one(conn,"SELECT MAX(version) AS version FROM schema_migrations")["version"]==4
            assert one(conn,"SELECT title,deadline,deadline_review_state,source_classification FROM opportunities")=={"title":"Preserved call","deadline":"2026-10-07","deadline_review_state":"none","source_classification":"unknown"}
            assert one(conn,"SELECT COUNT(*) AS count FROM opportunity_deadline_reviews")["count"]==0
            assert one(conn,"SELECT column_name FROM information_schema.columns WHERE table_name='verification_history' AND column_name='redirect_chain'")
            assert one(conn,"SELECT indexname FROM pg_indexes WHERE tablename='verification_history' AND indexname='idx_verification_history_opportunity_id'")
    finally:
        with psycopg.connect(URL,autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))
