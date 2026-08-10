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

def run_maintenance():
    with connect() as conn:
        asyncio.run(verify_all(conn))
        today = date.today()
        for s in all_rows(conn, "SELECT * FROM shortlists"):
            opp = one(conn, "SELECT * FROM opportunities WHERE id=?", (s["opportunity_id"],))
            if not opp or not opp.get("deadline"):
                continue
            days = (date.fromisoformat(opp["deadline"]) - today).days
            if not one(conn,"SELECT id FROM calendar_events WHERE user_id=? AND opportunity_id=? AND event_type='submission_deadline'",(s["user_id"],opp["id"])):
                conn.execute("INSERT INTO calendar_events(user_id,project_id,opportunity_id,title,event_type,due_on,status,source,notes,created_at,updated_at) VALUES(?,?,?,?,? ,?,'pending','shortlist','Verify the official deadline before acting.',?,?)",(s["user_id"],s["project_id"],opp["id"],opp["title"],"submission_deadline",opp["deadline"],now_iso(),now_iso()))
            if days in {30, 14, 7, 3, 1} and not one(conn, "SELECT id FROM notifications WHERE user_id=? AND related_opportunity_id=? AND kind=?", (s["user_id"], opp["id"], f"deadline_{days}")):
                conn.execute("INSERT INTO notifications(user_id,kind,title,message,read,related_opportunity_id,created_at) VALUES(?,?,?,?,0,?,?)", (s["user_id"], f"deadline_{days}", f"{days}-day submission reminder", f"{opp['title']} is due on {opp['deadline']}.", opp["id"], now_iso()))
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
