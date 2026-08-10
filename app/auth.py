from __future__ import annotations
import base64, hashlib, hmac, secrets, sqlite3
from datetime import UTC, datetime, timedelta
from fastapi import Depends, Header, HTTPException
from .config import settings
from .db import get_conn, one


def now_iso() -> str:
    return datetime.now(UTC).replace(tzinfo=None).isoformat(timespec="seconds")

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return base64.urlsafe_b64encode(salt + digest).decode()

def verify_password(password: str, stored: str) -> bool:
    try:
        raw = base64.urlsafe_b64decode(stored.encode())
        salt, expected = raw[:16], raw[16:]
        actual = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False

def issue_session(conn: sqlite3.Connection, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    expires = (datetime.now(UTC).replace(tzinfo=None)+timedelta(days=settings.session_days)).isoformat(timespec="seconds")
    conn.execute("INSERT INTO sessions(user_id,token_hash,expires_at,created_at) VALUES(?,?,?,?)",(user_id,token_hash,expires,now_iso()))
    conn.commit()
    return token

def get_current_user(authorization: str | None = Header(default=None), conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Authentication required")
    token_hash = hashlib.sha256(authorization[7:].encode()).hexdigest()
    row = one(conn,"SELECT * FROM sessions WHERE token_hash=?",(token_hash,))
    if not row or datetime.fromisoformat(row["expires_at"]) < datetime.now(UTC).replace(tzinfo=None):
        raise HTTPException(401, "Session expired")
    user = one(conn,"SELECT id,name,email,created_at FROM users WHERE id=?",(row["user_id"],))
    if not user: raise HTTPException(401,"User not found")
    return user
