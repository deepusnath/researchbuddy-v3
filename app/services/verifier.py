from __future__ import annotations
import hashlib, re, sqlite3
from datetime import datetime
import httpx
from ..db import all_rows, one

USER_AGENT = "ResearchBuddyOS/2.0 (academic opportunity verifier)"

def now_iso(): return datetime.utcnow().isoformat(timespec="seconds")
def _plain(html: str) -> str:
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.I|re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()
def _deadline_markers(deadline: str | None) -> list[str]:
    if not deadline: return []
    d = datetime.fromisoformat(str(deadline)[:10])
    return [f"{d.strftime('%B')} {d.day}, {d.year}", d.strftime("%B %d, %Y"), d.strftime("%Y-%m-%d"), d.strftime("%m/%d/%Y")]

async def verify_opportunity(conn: sqlite3.Connection, opp: dict) -> dict:
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent":USER_AGENT}) as client:
            r=await client.get(opp["official_url"]);r.raise_for_status()
        text=_plain(r.text);digest=hashlib.sha256(text[:500000].encode("utf-8",errors="ignore")).hexdigest()
        markers=_deadline_markers(opp.get("deadline"));deadline_present=(not markers) or any(m.lower() in text.lower() for m in markers)
        changed=bool(opp.get("source_hash") and opp.get("source_hash")!=digest)
        status="changed" if changed else "verified"
        note=("Source content changed since the previous check. " if changed else "")+("Stored deadline text found on page." if deadline_present else "Stored deadline was not found verbatim; human review recommended.")
        conn.execute("UPDATE opportunities SET source_hash=?,last_verified_at=?,verification_status=?,verification_note=?,updated_at=? WHERE id=?",(digest,now_iso(),status,note,now_iso(),opp["id"]));conn.commit()
        conn.execute("INSERT INTO verification_history(opportunity_id,checked_at,status,content_hash,deadline_present,http_status,note) VALUES(?,?,?,?,?,?,?)",(opp["id"],now_iso(),status,digest,1 if deadline_present else 0,r.status_code,note));conn.commit()
        return {"ok":True,"changed":changed,"deadline_present":deadline_present,"status_code":r.status_code}
    except Exception as e:
        note=f"Verification failed: {type(e).__name__}: {e}"
        conn.execute("UPDATE opportunities SET last_verified_at=?,verification_status='error',verification_note=?,updated_at=? WHERE id=?",(now_iso(),note,now_iso(),opp["id"]));conn.execute("INSERT INTO verification_history(opportunity_id,checked_at,status,note) VALUES(?,?,'error',?)",(opp["id"],now_iso(),note));conn.commit()
        return {"ok":False,"error":str(e)}

async def verify_all(conn: sqlite3.Connection) -> dict:
    started=now_iso();cur=conn.execute("INSERT INTO agent_runs(user_id,agent,status,summary,detail,started_at) VALUES(NULL,'Opportunity Verifier','running','Scheduled official-source verification','',?)",(started,));run_id=cur.lastrowid;conn.commit()
    opps=all_rows(conn,"SELECT * FROM opportunities");changed_ids=[];errors=0
    for opp in opps:
        result=await verify_opportunity(conn,opp)
        if result.get("changed"):changed_ids.append(opp["id"])
        if not result.get("ok"):errors+=1
    for oid in changed_ids:
        for s in all_rows(conn,"SELECT * FROM shortlists WHERE opportunity_id=?",(oid,)):
            existing=one(conn,"SELECT id FROM notifications WHERE user_id=? AND related_opportunity_id=? AND kind='source_changed' AND read=0",(s["user_id"],oid))
            if not existing:
                opp=one(conn,"SELECT * FROM opportunities WHERE id=?",(oid,))
                conn.execute("INSERT INTO notifications(user_id,kind,title,message,read,related_opportunity_id,created_at) VALUES(?,?,?,?,0,?,?)",(s["user_id"],"source_changed","CFP source changed",f"The official source for {opp['title']} changed. Re-check it before acting.",oid,now_iso()))
    summary=f"Verified {len(opps)} sources; {len(changed_ids)} changed; {errors} errors"
    conn.execute("UPDATE agent_runs SET status='completed',summary=?,finished_at=? WHERE id=?",(summary,now_iso(),run_id));conn.commit()
    return {"verified":len(opps),"changed":len(changed_ids),"errors":errors}
