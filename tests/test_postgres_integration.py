import os
from uuid import uuid4
import pytest
from app.auth import now_iso
from app.db import connect, init_db, one
from app.services.intelligence import portfolio_strategy, rebuild_graph
from app.services.library import save_item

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
        assert work["evidence_status"]=="metadata_only"
        assert graph["nodes"]>=5 and graph["edges"]>=4
        assert strategy["priorities"][0]["linked_works"]==1
        assert one(conn,"SELECT MAX(version) AS version FROM schema_migrations")["version"]==3
        conn.execute("DELETE FROM users WHERE id=?",(uid,));conn.commit()
