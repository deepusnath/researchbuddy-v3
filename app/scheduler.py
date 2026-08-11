from __future__ import annotations
import asyncio, threading
from datetime import date
from .config import settings
from .db import connect, all_rows, one
from .services.verifier import verify_all
from .auth import now_iso
from .services.intelligence import researcher_brief

_stop = threading.Event()
_thread = None

def sync_shortlist_deadlines(conn, today: date) -> None:
    rows = all_rows(conn, """SELECT s.user_id,s.project_id,o.id opportunity_id,o.title,
        CASE WHEN r.action='accept' AND r.candidate_deadline=o.deadline_candidate
          AND r.source_hash=o.source_hash AND r.final_url=o.verification_final_url
          THEN r.candidate_deadline ELSE o.deadline END deadline,
        CASE WHEN r.action='accept' AND r.candidate_deadline=o.deadline_candidate
          AND r.source_hash=o.source_hash AND r.final_url=o.verification_final_url
          THEN 1 ELSE 0 END accepted
        FROM shortlists s JOIN opportunities o ON o.id=s.opportunity_id
        LEFT JOIN opportunity_deadline_reviews r ON r.user_id=s.user_id AND r.opportunity_id=o.id""")
    for row in rows:
        if not row.get("deadline"):
            continue
        days = (date.fromisoformat(row["deadline"]) - today).days
        existing = one(conn,"SELECT id FROM calendar_events WHERE user_id=? AND opportunity_id=? AND event_type='submission_deadline' AND source IN ('shortlist','human_verified_deadline')",(row["user_id"],row["opportunity_id"]))
        source = "human_verified_deadline" if row["accepted"] else "shortlist"
        notes = "Deadline accepted from retained source evidence by this researcher." if row["accepted"] else "Verify the official deadline before acting."
        if existing:
            conn.execute("UPDATE calendar_events SET due_on=?,source=?,notes=?,updated_at=? WHERE id=?",(row["deadline"],source,notes,now_iso(),existing["id"]))
        else:
            conn.execute("INSERT INTO calendar_events(user_id,project_id,opportunity_id,title,event_type,due_on,status,source,notes,created_at,updated_at) VALUES(?,?,?,?,? ,?,'pending',?,?,?,?)",(row["user_id"],row["project_id"],row["opportunity_id"],row["title"],"submission_deadline",row["deadline"],source,notes,now_iso(),now_iso()))
        reminder_kind = f"deadline_{days}_{row['deadline']}"
        if days in {30, 14, 7, 3, 1} and not one(conn, "SELECT id FROM notifications WHERE user_id=? AND related_opportunity_id=? AND kind=?", (row["user_id"], row["opportunity_id"], reminder_kind)):
            conn.execute("INSERT INTO notifications(user_id,kind,title,message,read,related_opportunity_id,created_at) VALUES(?,?,?,?,0,?,?)", (row["user_id"], reminder_kind, f"{days}-day submission reminder", f"{row['title']} is due on {row['deadline']}.", row["opportunity_id"], now_iso()))

def run_maintenance():
    with connect() as conn:
        asyncio.run(verify_all(conn))
        today = date.today()
        sync_shortlist_deadlines(conn, today)
        conn.commit()
        for u in all_rows(conn,"SELECT id FROM users"):
            researcher_brief(conn,u["id"],"daily")
            if today.weekday()==0: researcher_brief(conn,u["id"],"weekly")

def _runner():
    delay = max(1, settings.verify_interval_hours) * 3600
    while not _stop.wait(delay):
        try:
            run_maintenance()
        except Exception:
            pass

def start_scheduler():
    global _thread
    if settings.scheduler_enabled and (_thread is None or not _thread.is_alive()):
        _stop.clear()
        _thread = threading.Thread(target=_runner, name="researchbuddy-scheduler", daemon=True)
        _thread.start()

def stop_scheduler():
    _stop.set()
