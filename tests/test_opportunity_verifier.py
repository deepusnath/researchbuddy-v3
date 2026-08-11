import asyncio
import gzip
import json
import socket
import sqlite3
from datetime import date, timedelta

import httpx
import pytest
from fastapi import HTTPException

from app.db import SCHEMA, one
from app.main import verify_one
from app.scheduler import sync_shortlist_deadlines
from app.services.verifier import PinnedNetworkBackend, verify_opportunity
from app.v3 import DeadlineReviewIn, conference_radar, journals, review_deadline, sync_shortlists, verification_history


def run(coroutine):
    return asyncio.run(coroutine)


def public_resolver(host, port, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


def private_resolver(host, port, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]


def db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO users(id,name,email,password_hash,created_at) VALUES(1,'R','r@example.org','x','now')")
    conn.commit()
    return conn


def add_opportunity(conn, *, url="https://official.example/cfp", deadline="2026-10-01", source_hash="", source_type="Official publisher"):
    cur = conn.execute(
        """INSERT INTO opportunities(owner_user_id,title,venue,opportunity_type,status,deadline,official_url,source_type,
        source_hash,verification_status,created_at,updated_at) VALUES(1,'Grounded call','Research venue','Conference','open',?,?,?,?,'unverified','now','now')""",
        (deadline, url, source_type, source_hash),
    )
    conn.commit()
    return one(conn, "SELECT * FROM opportunities WHERE id=?", (cur.lastrowid,))


def test_multiple_dates_are_retained_as_evidence_without_overwriting_deadline():
    conn = db()
    opp = add_opportunity(conn)

    def handler(request):
        html = "<h1>Call for papers</h1><p>Conference date December 1, 2026.</p><p>Submission deadline October 7, 2026.</p>"
        return httpx.Response(200, text=html, headers={"content-type": "text/html", "etag": "v1"}, request=request)

    result = run(verify_opportunity(conn, opp, transport=httpx.MockTransport(handler), resolver=public_resolver, today=date(2026, 8, 11)))
    stored = one(conn, "SELECT * FROM opportunities WHERE id=?", (opp["id"],))
    history = one(conn, "SELECT * FROM verification_history WHERE opportunity_id=?", (opp["id"],))

    assert result["ok"] and result["source_classification"] == "official"
    assert stored["deadline"] == "2026-10-01"
    assert stored["deadline_candidate"] == "2026-10-07"
    assert stored["deadline_review_state"] == "pending"
    assert len(json.loads(history["deadline_candidates"])) == 2
    assert history["etag"] == "v1" and history["content_length"] > 0


def test_redirect_and_domain_change_evidence_classifies_aggregator():
    conn = db()
    opp = add_opportunity(conn)

    def handler(request):
        if request.url.host == "official.example":
            return httpx.Response(302, headers={"location": "https://listings.example.net/cfp"}, request=request)
        return httpx.Response(200, text="Submission deadline October 7, 2026", headers={"content-type": "text/plain"}, request=request)

    result = run(verify_opportunity(conn, opp, transport=httpx.MockTransport(handler), resolver=public_resolver, today=date(2026, 8, 11)))
    history = one(conn, "SELECT * FROM verification_history WHERE opportunity_id=?", (opp["id"],))

    assert result["domain_changed"] and result["source_classification"] == "aggregator"
    assert history["initial_domain"] == "official.example"
    assert history["final_domain"] == "listings.example.net"
    assert json.loads(history["redirect_chain"])[0]["status"] == 302


def test_redirect_to_private_target_is_blocked_before_second_request():
    conn = db();opp = add_opportunity(conn);calls = 0

    def resolver(host, port, **kwargs):
        address = "127.0.0.1" if host == "internal.example" else "93.184.216.34"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(302, headers={"location": "http://internal.example/admin"}, request=request)

    result = run(verify_opportunity(conn, opp, transport=httpx.MockTransport(handler), resolver=resolver))
    history = one(conn, "SELECT * FROM verification_history WHERE opportunity_id=?", (opp["id"],))
    assert result["error"]["code"] == "unsafe_url" and calls == 1
    assert history["final_domain"] == "internal.example"
    assert json.loads(history["redirect_chain"])[0]["to"] == "http://internal.example/admin"


def test_pinned_network_backend_connects_only_to_prevalidated_address():
    class RecordingBackend:
        def __init__(self):self.hosts=[]
        async def connect_tcp(self,host,port,**kwargs):self.hosts.append(host);return object()
        async def sleep(self,seconds):return None

    delegate=RecordingBackend();backend=PinnedNetworkBackend(delegate)
    backend.approve("rebind.example",443,("93.184.216.34",))
    run(backend.connect_tcp("rebind.example",443))
    assert delegate.hosts==["93.184.216.34"]


def test_changed_page_and_expired_source_are_distinct_states():
    conn = db()
    opp = add_opportunity(conn)
    pages = iter(("Submission deadline October 7, 2026", "Submission deadline October 8, 2026"))

    def handler(request):
        return httpx.Response(200, text=next(pages), headers={"content-type": "text/html"}, request=request)

    transport = httpx.MockTransport(handler)
    first = run(verify_opportunity(conn, opp, transport=transport, resolver=public_resolver, today=date(2026, 8, 11)))
    refreshed = one(conn, "SELECT * FROM opportunities WHERE id=?", (opp["id"],))
    second = run(verify_opportunity(conn, refreshed, transport=transport, resolver=public_resolver, today=date(2026, 8, 11)))
    expired = add_opportunity(conn, url="https://official.example/old", deadline="2020-01-01")
    expired_result = run(verify_opportunity(conn, expired, transport=httpx.MockTransport(lambda request: httpx.Response(200, text="Closed call", headers={"content-type": "text/html"}, request=request)), resolver=public_resolver, today=date(2026, 8, 11)))

    assert first["source_classification"] == "official"
    assert second["changed"] and second["source_classification"] == "official"
    assert expired_result["source_classification"] == "expired"


def test_unsafe_private_target_is_blocked_before_transport_request():
    conn = db()
    opp = add_opportunity(conn, url="http://127.0.0.1/admin")
    called = False

    def handler(request):
        nonlocal called
        called = True
        return httpx.Response(200, text="should not load", request=request)

    result = run(verify_opportunity(conn, opp, transport=httpx.MockTransport(handler), resolver=private_resolver))
    history = one(conn, "SELECT * FROM verification_history WHERE opportunity_id=?", (opp["id"],))

    assert not result["ok"] and result["error"]["code"] == "unsafe_url"
    assert not called
    assert history["source_classification"] == "inaccessible"


def test_http_failure_is_persisted_without_leaking_transport_details():
    conn = db()
    opp = add_opportunity(conn)

    def handler(request):
        return httpx.Response(503, text="private upstream diagnostics", request=request)

    result = run(verify_opportunity(conn, opp, transport=httpx.MockTransport(handler), resolver=public_resolver))
    history = one(conn, "SELECT * FROM verification_history WHERE opportunity_id=?", (opp["id"],))

    assert result["error"] == {"code": "http_error", "message": "Source returned HTTP 503"}
    assert history["http_status"] == 503 and history["error_code"] == "http_error"
    assert "private upstream" not in history["note"]


def test_bounded_fetch_failures_are_normalized_and_persisted():
    def timeout(request):raise httpx.ReadTimeout("private timeout detail",request=request)
    def transport_error(request):raise httpx.ConnectError("private connect detail",request=request)
    scenarios=(
        ("timeout",timeout),
        ("transport_error",transport_error),
        ("unsupported_content",lambda request:httpx.Response(200,content=b"pdf",headers={"content-type":"application/pdf"},request=request)),
        ("unsupported_content",lambda request:httpx.Response(200,content=b"binary",request=request)),
        ("unsupported_content",lambda request:httpx.Response(200,content=b"archive",headers={"content-type":"application/x-text/html-archive"},request=request)),
        ("unsupported_encoding",lambda request:httpx.Response(200,content=gzip.compress(b"compressed"),headers={"content-type":"text/html","content-encoding":"gzip"},request=request)),
        ("response_too_large",lambda request:httpx.Response(200,content=b"",headers={"content-type":"text/html","content-length":"2000001"},request=request)),
        ("invalid_redirect",lambda request:httpx.Response(302,request=request)),
        ("too_many_redirects",lambda request:httpx.Response(302,headers={"location":"/again"},request=request)),
    )
    for expected,handler in scenarios:
        conn=db();opp=add_opportunity(conn)
        result=run(verify_opportunity(conn,opp,transport=httpx.MockTransport(handler),resolver=public_resolver))
        history=one(conn,"SELECT * FROM verification_history WHERE opportunity_id=?",(opp["id"],))
        assert result["error"]["code"]==expected
        assert history["error_code"]==expected and history["source_classification"]=="inaccessible"
        assert "private" not in history["note"]


def test_human_review_accepts_candidate_and_updates_calendar_explicitly():
    conn = db()
    opp = add_opportunity(conn)
    conn.execute("UPDATE opportunities SET deadline_candidate='2026-10-07',deadline_candidate_confidence=0.95,deadline_candidate_evidence='Submission deadline October 7, 2026',deadline_review_state='pending' WHERE id=?", (opp["id"],))
    conn.execute("INSERT INTO calendar_events(user_id,opportunity_id,title,event_type,due_on,status,source,created_at,updated_at) VALUES(1,?,'Grounded call','submission_deadline','2026-10-01','pending','shortlist','now','now')", (opp["id"],))
    conn.commit()

    reviewed = review_deadline(opp["id"], DeadlineReviewIn(action="accept",candidate="2026-10-07"), {"id": 1}, conn)
    event = one(conn, "SELECT * FROM calendar_events WHERE opportunity_id=?", (opp["id"],))
    history = one(conn, "SELECT * FROM verification_history WHERE opportunity_id=? ORDER BY id DESC", (opp["id"],))

    assert reviewed["deadline"] == "2026-10-07" and reviewed["source_deadline"] == "2026-10-01" and reviewed["deadline_review_state"] == "accepted"
    assert event["due_on"] == "2026-10-07" and event["source"] == "human_verified_deadline"
    assert history["status"] == "human_accepted"


def test_global_deadline_review_is_user_scoped():
    conn=db();conn.execute("INSERT INTO users(id,name,email,password_hash,created_at) VALUES(2,'S','s@example.org','x','now')")
    opp=add_opportunity(conn);conn.execute("UPDATE opportunities SET owner_user_id=NULL,deadline_candidate='2026-10-07',deadline_candidate_confidence=0.95 WHERE id=?",(opp["id"],))
    for user_id in (1,2):
        conn.execute("INSERT INTO calendar_events(user_id,opportunity_id,title,event_type,due_on,status,source,created_at,updated_at) VALUES(?,?,'Global call','submission_deadline','2026-10-01','pending','shortlist','now','now')",(user_id,opp["id"]))
    conn.commit()

    review_deadline(opp["id"],DeadlineReviewIn(action="accept",candidate="2026-10-07"),{"id":1},conn)
    source=one(conn,"SELECT deadline,deadline_review_state FROM opportunities WHERE id=?",(opp["id"],))
    first=one(conn,"SELECT due_on FROM calendar_events WHERE user_id=1 AND opportunity_id=?",(opp["id"],))
    second=one(conn,"SELECT due_on FROM calendar_events WHERE user_id=2 AND opportunity_id=?",(opp["id"],))
    assert source=={"deadline":"2026-10-01","deadline_review_state":"none"}
    assert first["due_on"]=="2026-10-07" and second["due_on"]=="2026-10-01"
    assert one(conn,"SELECT COUNT(*) AS count FROM opportunity_deadline_reviews WHERE user_id=1")["count"]==1
    assert one(conn,"SELECT COUNT(*) AS count FROM opportunity_deadline_reviews WHERE user_id=2")["count"]==0


def test_interactive_verification_cannot_mutate_shared_sources():
    conn=db();opp=add_opportunity(conn)
    conn.execute("UPDATE opportunities SET owner_user_id=NULL WHERE id=?",(opp["id"],));conn.commit()
    with pytest.raises(HTTPException) as exc:
        run(verify_one(opp["id"],{"id":1},conn))
    assert exc.value.status_code==403


def test_reject_without_source_deadline_removes_derived_calendar_event():
    conn=db();opp=add_opportunity(conn,deadline=None)
    conn.execute("UPDATE opportunities SET deadline_candidate='2026-10-07',deadline_candidate_confidence=0.9 WHERE id=?",(opp["id"],));conn.commit()
    review_deadline(opp["id"],DeadlineReviewIn(action="accept",candidate="2026-10-07"),{"id":1},conn)
    conn.execute("INSERT INTO calendar_events(user_id,opportunity_id,title,event_type,due_on,status,source,created_at,updated_at) VALUES(1,?,'Call','submission_deadline','2026-10-07','pending','human_verified_deadline','now','now')",(opp["id"],));conn.commit()
    reviewed=review_deadline(opp["id"],DeadlineReviewIn(action="reject",candidate="2026-10-07"),{"id":1},conn)
    assert reviewed["deadline"] is None and reviewed["deadline_review_state"]=="rejected"
    assert one(conn,"SELECT id FROM calendar_events WHERE opportunity_id=?",(opp["id"],)) is None


def test_new_candidate_invalidates_accepted_review_and_calendar_projection():
    conn=db();opp=add_opportunity(conn,deadline=None)
    conn.execute("UPDATE opportunities SET deadline_candidate='2026-10-07',deadline_candidate_confidence=0.9 WHERE id=?",(opp["id"],));conn.commit()
    review_deadline(opp["id"],DeadlineReviewIn(action="accept",candidate="2026-10-07"),{"id":1},conn)
    conn.execute("INSERT INTO calendar_events(user_id,opportunity_id,title,event_type,due_on,status,source,created_at,updated_at) VALUES(1,?,'Call','submission_deadline','2026-10-07','pending','human_verified_deadline','now','now')",(opp["id"],));conn.commit()
    refreshed=one(conn,"SELECT * FROM opportunities WHERE id=?",(opp["id"],))

    result=run(verify_opportunity(conn,refreshed,transport=httpx.MockTransport(lambda request:httpx.Response(200,text="Submission deadline October 8, 2026",headers={"content-type":"text/html"},request=request)),resolver=public_resolver,today=date(2026,8,11)))
    assert result["deadline_candidate"]["date"]=="2026-10-08"
    assert one(conn,"SELECT id FROM calendar_events WHERE opportunity_id=?",(opp["id"],)) is None
    assert one(conn,"SELECT action FROM opportunity_deadline_reviews WHERE user_id=1 AND opportunity_id=?",(opp["id"],))["action"]=="stale"


def test_same_candidate_with_changed_evidence_invalidates_acceptance():
    conn=db();opp=add_opportunity(conn,deadline=None)
    first=run(verify_opportunity(conn,opp,transport=httpx.MockTransport(lambda request:httpx.Response(200,text="Submission deadline October 7, 2026",headers={"content-type":"text/html"},request=request)),resolver=public_resolver,today=date(2026,8,11)))
    assert first["deadline_candidate"]["date"]=="2026-10-07"
    review_deadline(opp["id"],DeadlineReviewIn(action="accept",candidate="2026-10-07"),{"id":1},conn)
    conn.execute("INSERT INTO calendar_events(user_id,opportunity_id,title,event_type,due_on,status,source,created_at,updated_at) VALUES(1,?,'Call','submission_deadline','2026-10-07','pending','human_verified_deadline','now','now')",(opp["id"],));conn.commit()
    refreshed=one(conn,"SELECT * FROM opportunities WHERE id=?",(opp["id"],))
    run(verify_opportunity(conn,refreshed,transport=httpx.MockTransport(lambda request:httpx.Response(200,text="Updated call. Submission deadline October 7, 2026",headers={"content-type":"text/html"},request=request)),resolver=public_resolver,today=date(2026,8,11)))
    assert one(conn,"SELECT action FROM opportunity_deadline_reviews WHERE user_id=1 AND opportunity_id=?",(opp["id"],))["action"]=="stale"
    assert one(conn,"SELECT id FROM calendar_events WHERE opportunity_id=? AND source='human_verified_deadline'",(opp["id"],)) is None


def test_accepted_deadline_survives_next_unchanged_check_after_change():
    conn=db();opp=add_opportunity(conn,deadline=None)
    first=httpx.MockTransport(lambda request:httpx.Response(200,text="Submission deadline October 6, 2026",headers={"content-type":"text/html"},request=request))
    run(verify_opportunity(conn,opp,transport=first,resolver=public_resolver,today=date(2026,8,11)))
    refreshed=one(conn,"SELECT * FROM opportunities WHERE id=?",(opp["id"],))
    changed_page="Updated call. Submission deadline October 7, 2026"
    run(verify_opportunity(conn,refreshed,transport=httpx.MockTransport(lambda request:httpx.Response(200,text=changed_page,headers={"content-type":"text/html"},request=request)),resolver=public_resolver,today=date(2026,8,11)))
    review_deadline(opp["id"],DeadlineReviewIn(action="accept",candidate="2026-10-07"),{"id":1},conn)
    refreshed=one(conn,"SELECT * FROM opportunities WHERE id=?",(opp["id"],))
    result=run(verify_opportunity(conn,refreshed,transport=httpx.MockTransport(lambda request:httpx.Response(200,text=changed_page,headers={"content-type":"text/html"},request=request)),resolver=public_resolver,today=date(2026,8,11)))
    assert result["source_classification"]=="official" and not result["changed"]
    assert one(conn,"SELECT action FROM opportunity_deadline_reviews WHERE opportunity_id=?",(opp["id"],))["action"]=="accept"


def test_full_extracted_content_hash_invalidates_evidence_after_old_hash_boundary():
    conn=db();opp=add_opportunity(conn,deadline=None)
    prefix="x"*500100
    first_text=prefix+"A Submission deadline October 7, 2026"
    run(verify_opportunity(conn,opp,transport=httpx.MockTransport(lambda request:httpx.Response(200,text=first_text,headers={"content-type":"text/html"},request=request)),resolver=public_resolver,today=date(2026,8,11)))
    review_deadline(opp["id"],DeadlineReviewIn(action="accept",candidate="2026-10-07"),{"id":1},conn)
    refreshed=one(conn,"SELECT * FROM opportunities WHERE id=?",(opp["id"],))
    second_text=prefix+"B Submission deadline October 7, 2026"
    run(verify_opportunity(conn,refreshed,transport=httpx.MockTransport(lambda request:httpx.Response(200,text=second_text,headers={"content-type":"text/html"},request=request)),resolver=public_resolver,today=date(2026,8,11)))
    assert one(conn,"SELECT action FROM opportunity_deadline_reviews WHERE opportunity_id=?",(opp["id"],))["action"]=="stale"


def test_verification_failure_invalidates_accepted_deadline():
    conn=db();opp=add_opportunity(conn,deadline=None)
    run(verify_opportunity(conn,opp,transport=httpx.MockTransport(lambda request:httpx.Response(200,text="Submission deadline October 7, 2026",headers={"content-type":"text/html"},request=request)),resolver=public_resolver,today=date(2026,8,11)))
    review_deadline(opp["id"],DeadlineReviewIn(action="accept",candidate="2026-10-07"),{"id":1},conn)
    conn.execute("INSERT INTO calendar_events(user_id,opportunity_id,title,event_type,due_on,status,source,created_at,updated_at) VALUES(1,?,'Call','submission_deadline','2026-10-07','pending','human_verified_deadline','now','now')",(opp["id"],));conn.commit()
    refreshed=one(conn,"SELECT * FROM opportunities WHERE id=?",(opp["id"],))
    result=run(verify_opportunity(conn,refreshed,transport=httpx.MockTransport(lambda request:httpx.Response(503,request=request)),resolver=public_resolver,actor_user_id=1))
    assert result["error"]["code"]=="http_error"
    assert one(conn,"SELECT action FROM opportunity_deadline_reviews WHERE user_id=1 AND opportunity_id=?",(opp["id"],))["action"]=="stale"
    assert one(conn,"SELECT id FROM calendar_events WHERE opportunity_id=? AND source='human_verified_deadline'",(opp["id"],)) is None
    failed=one(conn,"SELECT deadline_candidate,deadline_review_state FROM opportunities WHERE id=?",(opp["id"],))
    assert failed=={"deadline_candidate":None,"deadline_review_state":"needs_review"}
    with pytest.raises(HTTPException) as exc:
        review_deadline(opp["id"],DeadlineReviewIn(action="accept",candidate="2026-10-07"),{"id":1},conn)
    assert exc.value.status_code==409


def test_deadline_review_never_mutates_manual_calendar_entries():
    conn=db();opp=add_opportunity(conn,deadline=None)
    conn.execute("UPDATE opportunities SET deadline_candidate='2026-10-07',deadline_candidate_confidence=0.9 WHERE id=?",(opp["id"],))
    conn.execute("INSERT INTO calendar_events(user_id,opportunity_id,title,event_type,due_on,status,source,created_at,updated_at) VALUES(1,?,'My manual date','submission_deadline','2026-09-01','pending','manual','now','now')",(opp["id"],));conn.commit()
    review_deadline(opp["id"],DeadlineReviewIn(action="accept",candidate="2026-10-07"),{"id":1},conn)
    review_deadline(opp["id"],DeadlineReviewIn(action="reject",candidate="2026-10-07"),{"id":1},conn)
    manual=one(conn,"SELECT due_on,source FROM calendar_events WHERE opportunity_id=?",(opp["id"],))
    assert manual=={"due_on":"2026-09-01","source":"manual"}


def test_scheduled_calendar_and_reminder_use_accepted_effective_deadline():
    conn=db();candidate=(date.today()+timedelta(days=7)).isoformat();opp=add_opportunity(conn,deadline=None)
    project_id=conn.execute("INSERT INTO projects(user_id,title,created_at,updated_at) VALUES(1,'Project','now','now')").lastrowid
    conn.execute("UPDATE opportunities SET deadline_candidate=?,deadline_candidate_confidence=0.9,source_hash='hash',verification_final_url=official_url,source_classification='official' WHERE id=?",(candidate,opp["id"]))
    conn.execute("INSERT INTO shortlists(user_id,opportunity_id,project_id,created_at) VALUES(1,?,?,'now')",(opp["id"],project_id));conn.commit()
    review_deadline(opp["id"],DeadlineReviewIn(action="accept",candidate=candidate),{"id":1},conn)
    sync_shortlist_deadlines(conn,date.today());conn.commit()
    event=one(conn,"SELECT due_on,source FROM calendar_events WHERE user_id=1 AND opportunity_id=?",(opp["id"],))
    notification=one(conn,"SELECT kind,message FROM notifications WHERE user_id=1 AND related_opportunity_id=?",(opp["id"],))
    assert event=={"due_on":candidate,"source":"human_verified_deadline"}
    assert notification["kind"]==f"deadline_7_{candidate}" and candidate in notification["message"]


def test_radars_and_manual_calendar_sync_use_user_accepted_deadline():
    conn=db();candidate="2026-10-07";opp=add_opportunity(conn,deadline="2026-10-01")
    project_id=conn.execute("INSERT INTO projects(user_id,title,created_at,updated_at) VALUES(1,'Project','now','now')").lastrowid
    conn.execute("UPDATE opportunities SET deadline_candidate=?,deadline_candidate_confidence=0.9,source_hash='hash',verification_final_url=official_url,source_classification='official' WHERE id=?",(candidate,opp["id"]))
    conn.execute("INSERT INTO shortlists(user_id,opportunity_id,project_id,created_at) VALUES(1,?,?,'now')",(opp["id"],project_id));conn.commit()
    review_deadline(opp["id"],DeadlineReviewIn(action="accept",candidate=candidate),{"id":1},conn)
    conn.execute("UPDATE opportunities SET source_classification='expired' WHERE id=?",(opp["id"],));conn.commit()
    conn.execute("UPDATE opportunities SET opportunity_type='Conference special issue' WHERE id=?",(opp["id"],));conn.commit()
    conferences=conference_radar(user={"id":1},conn=conn)
    journal_calls=run(journals(q="",user={"id":1},conn=conn))["calls"]
    assert conferences[0]["deadline"]==candidate and conferences[0]["deadline_review_state"]=="accepted"
    assert journal_calls[0]["deadline"]==candidate and journal_calls[0]["deadline_review_state"]=="accepted"
    sync_shortlists(user={"id":1},conn=conn)
    event=one(conn,"SELECT due_on,source,notes FROM calendar_events WHERE opportunity_id=?",(opp["id"],))
    assert event["due_on"]==candidate and event["source"]=="human_verified_deadline" and "accepted" in event["notes"]


def test_verification_history_is_bounded_and_does_not_duplicate_evidence():
    conn=db();opp=add_opportunity(conn)
    for index in range(205):
        conn.execute("INSERT INTO verification_history(opportunity_id,checked_at,status,note) VALUES(?,'now','verified',?)",(opp["id"],str(index)))
    conn.commit()
    run(verify_opportunity(conn,opp,transport=httpx.MockTransport(lambda request:httpx.Response(200,text="Submission deadline October 7, 2026",headers={"content-type":"text/html"},request=request)),resolver=public_resolver,today=date(2026,8,11)))
    assert one(conn,"SELECT COUNT(*) AS count FROM verification_history WHERE opportunity_id=?",(opp["id"],))["count"]==200
    latest=one(conn,"SELECT deadline_candidates,extraction_evidence FROM verification_history WHERE opportunity_id=? ORDER BY id DESC",(opp["id"],))
    assert json.loads(latest["deadline_candidates"])[0]["evidence"]
    assert json.loads(latest["extraction_evidence"])==[]


def test_verification_history_is_user_scoped_and_cursor_paginated():
    conn=db();conn.execute("INSERT INTO users(id,name,email,password_hash,created_at) VALUES(2,'S','s@example.org','x','now')");opp=add_opportunity(conn)
    for index,user_id in enumerate((None,1,2,None),start=1):
        conn.execute("INSERT INTO verification_history(opportunity_id,user_id,checked_at,status,note) VALUES(?,?,?,'verified',?)",(opp["id"],user_id,f"2026-08-11T00:00:0{index}",f"event {index}"))
    conn.commit()
    first=verification_history(opp["id"],before_id=None,limit=2,user={"id":1},conn=conn)
    second=verification_history(opp["id"],before_id=first["next_cursor"],limit=2,user={"id":1},conn=conn)
    assert first["has_more"] and len(first["items"])==2
    assert not second["has_more"] and len(second["items"])==1
    assert all(row["user_id"] in (None,1) for row in first["items"]+second["items"])
