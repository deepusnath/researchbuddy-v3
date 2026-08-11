from fastapi.testclient import TestClient
from app.db import connect, get_conn, init_db
from app.main import app

def client_for(tmp_path):
    url=f"sqlite:///{tmp_path/'api.db'}";init_db(url)
    def override():
        conn=connect(url)
        try:yield conn
        finally:conn.close()
    app.dependency_overrides[get_conn]=override
    return TestClient(app)

def register(client):
    response=client.post("/api/auth/register",json={"name":"Researcher","email":"researcher@example.org","password":"correct-horse-battery"})
    assert response.status_code==200,response.text
    return response.json()["token"]

def test_authenticated_v3_library_calendar_and_logout(tmp_path):
    client=client_for(tmp_path);token=register(client);headers={"Authorization":f"Bearer {token}"}
    project=client.post("/api/projects",headers=headers,json={"title":"Grounded project","evidence_status":"conceptual"})
    assert project.status_code==200
    saved=client.post("/api/v3/library",headers=headers,json={"title":"Verified metadata record","provider":"manual","external_id":"work-1","project_id":project.json()["id"]})
    assert saved.status_code==200 and saved.json()["evidence_status"]=="metadata_only"
    event=client.post("/api/v3/calendar",headers=headers,json={"title":"Review evidence","due_on":"2026-09-01","project_id":project.json()["id"]})
    assert event.status_code==200
    assert client.get("/api/v3/calendar",headers=headers).json()[0]["title"]=="Review evidence"
    assert client.post("/api/auth/logout",headers=headers).status_code==200
    assert client.get("/api/me",headers=headers).status_code==401
    app.dependency_overrides.clear()

def test_security_headers_and_hidden_maintenance_endpoint(tmp_path):
    client=client_for(tmp_path)
    response=client.get("/api/health",headers={"x-forwarded-proto":"https"})
    assert response.status_code==200 and response.json()["version"]=="3.3.0"
    assert response.json()["database"]=="sqlite" and response.json()["schema_version"]==4
    assert response.headers["x-content-type-options"]=="nosniff"
    assert response.headers["x-frame-options"]=="DENY"
    assert "max-age" in response.headers["strict-transport-security"]
    assert client.post("/api/internal/maintenance",headers={"X-Maintenance-Token":"wrong"}).status_code==404
    app.dependency_overrides.clear()

def test_login_throttles_repeated_failures(tmp_path):
    client=client_for(tmp_path);register(client)
    for _ in range(10):
        assert client.post("/api/auth/login",json={"email":"researcher@example.org","password":"wrong-password"}).status_code==401
    assert client.post("/api/auth/login",json={"email":"researcher@example.org","password":"wrong-password"}).status_code==429
    app.dependency_overrides.clear()

def test_opportunity_rejects_unsafe_url_scheme(tmp_path):
    client=client_for(tmp_path);token=register(client);headers={"Authorization":f"Bearer {token}"}
    response=client.post("/api/opportunities",headers=headers,json={"title":"Unsafe","venue":"Unknown","official_url":"file:///etc/passwd"})
    assert response.status_code==422
    app.dependency_overrides.clear()
