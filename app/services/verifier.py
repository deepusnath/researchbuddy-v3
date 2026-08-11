from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import ipaddress
import json
import re
import socket
import sqlite3
import threading
from datetime import UTC, date, datetime
from typing import Any, Callable
from urllib.parse import urljoin, urlsplit

import httpx
import httpcore

from ..db import all_rows, one

USER_AGENT = "ResearchBuddyOS/3.3 (academic opportunity verifier)"
MAX_REDIRECTS = 5
MAX_RESPONSE_BYTES = 2_000_000
ALLOWED_PORTS = {None, 80, 443}
DATE_PATTERNS = (
    (re.compile(r"\b(20\d{2}-\d{1,2}-\d{1,2})\b"), ("%Y-%m-%d",)),
    (re.compile(r"\b([A-Z][a-z]+\s+\d{1,2}(?:st|nd|rd|th)?[,]?\s+20\d{2})\b"), ("%B %d, %Y", "%B %d %Y")),
    (re.compile(r"\b(\d{1,2}\s+[A-Z][a-z]+[,]?\s+20\d{2})\b"), ("%d %B, %Y", "%d %B %Y")),
)
DEADLINE_TERMS = ("deadline", "submission", "submit by", "due date", "closes", "closing date")
MAX_DEADLINE_CANDIDATES = 50
MAX_VERIFY_CONCURRENCY = 5
DNS_TIMEOUT_SECONDS = 5
MAX_HISTORY_ENTRIES_PER_OPPORTUNITY = 200
_DNS_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=MAX_VERIFY_CONCURRENCY, thread_name_prefix="researchbuddy-dns")
_DNS_RESOLVER_SLOTS = threading.BoundedSemaphore(MAX_VERIFY_CONCURRENCY)


class UnsafeVerificationURL(ValueError):
    pass


class VerificationFetchError(RuntimeError):
    def __init__(self, code: str, message: str, http_status: int | None = None, evidence: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.http_status = http_status
        self.evidence = evidence or {}


class DeadlineReviewError(ValueError):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


def now_iso() -> str:
    return datetime.now(UTC).replace(tzinfo=None).isoformat(timespec="seconds")


def _plain(html: str) -> str:
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.I | re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _hostname(url: str) -> str:
    return (urlsplit(url).hostname or "").rstrip(".").lower()


def _site_domain(hostname: str) -> str:
    return hostname[4:] if hostname.startswith("www.") else hostname


def validate_public_url(url: str, resolver: Callable[..., Any] = socket.getaddrinfo) -> tuple[str, ...]:
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise UnsafeVerificationURL("Malformed verification URL") from exc
    if parsed.scheme not in {"http", "https"}:
        raise UnsafeVerificationURL("Only HTTP and HTTPS verification URLs are allowed")
    if not parsed.hostname or parsed.username or parsed.password:
        raise UnsafeVerificationURL("Verification URL must have a public hostname and no embedded credentials")
    if port not in ALLOWED_PORTS:
        raise UnsafeVerificationURL("Verification URL uses a disallowed port")
    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise UnsafeVerificationURL("Private network targets are not allowed")
    try:
        addresses = {item[4][0].split("%", 1)[0] for item in resolver(host, port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)}
    except OSError as exc:
        raise UnsafeVerificationURL("Verification hostname could not be resolved") from exc
    if not addresses:
        raise UnsafeVerificationURL("Verification hostname did not resolve")
    for address in addresses:
        try:
            parsed_address = ipaddress.ip_address(address)
        except ValueError as exc:
            raise UnsafeVerificationURL("Verification hostname returned an invalid address") from exc
        if not parsed_address.is_global:
            raise UnsafeVerificationURL("Private or non-routable network targets are not allowed")
    return tuple(sorted(addresses))


async def resolve_public_url(url: str, resolver: Callable[..., Any] = socket.getaddrinfo) -> tuple[str, ...]:
    if not _DNS_RESOLVER_SLOTS.acquire(blocking=False):
        raise UnsafeVerificationURL("Verification hostname resolver capacity is temporarily exhausted")
    job = _DNS_EXECUTOR.submit(validate_public_url, url, resolver)
    job.add_done_callback(lambda _: _DNS_RESOLVER_SLOTS.release())
    try:
        return await asyncio.wait_for(asyncio.wrap_future(job), timeout=DNS_TIMEOUT_SECONDS)
    except TimeoutError as exc:
        raise UnsafeVerificationURL("Verification hostname resolution timed out") from exc


class PinnedNetworkBackend(httpcore.AsyncNetworkBackend):
    """Connect to the exact public addresses approved before each request."""

    def __init__(self, delegate: httpcore.AsyncNetworkBackend | None = None):
        self._delegate = delegate or httpcore.AnyIOBackend()
        self._approved: dict[tuple[str, int], tuple[str, ...]] = {}

    def approve(self, host: str, port: int, addresses: tuple[str, ...]) -> None:
        self._approved[(host.lower(), port)] = addresses

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        normalized = host.decode("ascii") if isinstance(host, bytes) else host
        addresses = self._approved.get((normalized.lower(), port), ())
        if not addresses:
            raise httpcore.ConnectError("Destination was not approved by the verification resolver")
        last_error: Exception | None = None
        for address in addresses:
            try:
                return await self._delegate.connect_tcp(address, port, timeout=timeout, local_address=local_address, socket_options=socket_options)
            except httpcore.NetworkError as exc:
                last_error = exc
        if last_error:
            raise last_error
        raise httpcore.ConnectError("No approved destination was available")

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise httpcore.ConnectError("Unix sockets are not allowed for opportunity verification")

    async def sleep(self, seconds):
        await self._delegate.sleep(seconds)


class _CoreResponseStream(httpx.AsyncByteStream):
    def __init__(self, stream):
        self._stream = stream

    async def __aiter__(self):
        async for chunk in self._stream:
            yield chunk

    async def aclose(self):
        await self._stream.aclose()


class PinnedHTTPTransport(httpx.AsyncBaseTransport):
    def __init__(self, network_backend: PinnedNetworkBackend):
        self._pool = httpcore.AsyncConnectionPool(
            network_backend=network_backend,
            max_connections=5,
            max_keepalive_connections=0,
            retries=0,
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        core_request = httpcore.Request(
            method=request.method,
            url=str(request.url),
            headers=request.headers.raw,
            content=request.stream,
            extensions=request.extensions,
        )
        try:
            response = await self._pool.handle_async_request(core_request)
        except httpcore.TimeoutException as exc:
            raise httpx.TimeoutException("Pinned source request timed out", request=request) from exc
        except (httpcore.NetworkError, httpcore.ProtocolError) as exc:
            raise httpx.TransportError("Pinned source request failed", request=request) from exc
        return httpx.Response(
            status_code=response.status,
            headers=response.headers,
            stream=_CoreResponseStream(response.stream),
            extensions=response.extensions,
            request=request,
        )

    async def aclose(self) -> None:
        await self._pool.aclose()


def _parse_date(value: str, formats: tuple[str, ...]) -> date | None:
    normalized = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", value, flags=re.I)
    for fmt in formats:
        try:
            return datetime.strptime(normalized, fmt).date()
        except ValueError:
            continue
    return None


def extract_deadline_candidates(text: str, classification: str, today: date | None = None) -> list[dict[str, Any]]:
    today = today or date.today()
    candidates: dict[str, dict[str, Any]] = {}
    for pattern, formats in DATE_PATTERNS:
        for match in pattern.finditer(text):
            parsed = _parse_date(match.group(1), formats)
            if not parsed:
                continue
            start, end = max(0, match.start() - 100), min(len(text), match.end() + 100)
            evidence = text[start:end].strip()
            context = evidence.lower()
            term = next((item for item in DEADLINE_TERMS if item in context), "")
            confidence = 0.35 + (0.35 if term else 0.0) + (0.15 if classification == "official" else 0.0)
            if parsed >= today:
                confidence += 0.1
            value = parsed.isoformat()
            candidate = {
                "date": value,
                "confidence": round(min(confidence, 0.95), 2),
                "label": term or "unlabeled date",
                "evidence": evidence[:240],
            }
            if value not in candidates or candidate["confidence"] > candidates[value]["confidence"]:
                candidates[value] = candidate
            if len(candidates) >= MAX_DEADLINE_CANDIDATES:
                break
        if len(candidates) >= MAX_DEADLINE_CANDIDATES:
            break
    return sorted(candidates.values(), key=lambda item: (-item["confidence"], item["date"]))


def _deadline_markers(deadline: str | None) -> list[str]:
    if not deadline:
        return []
    parsed = datetime.fromisoformat(str(deadline)[:10])
    return [
        f"{parsed.strftime('%B')} {parsed.day}, {parsed.year}",
        parsed.strftime("%B %d, %Y"),
        parsed.strftime("%Y-%m-%d"),
        parsed.strftime("%m/%d/%Y"),
    ]


async def _fetch_public_page(
    url: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Callable[..., Any] = socket.getaddrinfo,
) -> dict[str, Any]:
    requested_url = url
    current_url = requested_url
    redirects: list[dict[str, Any]] = []
    timeout = httpx.Timeout(20.0, connect=8.0)
    pinned_backend = PinnedNetworkBackend() if transport is None else None
    active_transport = transport or PinnedHTTPTransport(pinned_backend)
    async with httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=False,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,text/plain;q=0.9", "Accept-Encoding": "identity"},
        transport=active_transport,
    ) as client:
        for _ in range(MAX_REDIRECTS + 1):
            partial_evidence = {"requested_url": requested_url, "final_url": current_url, "redirects": redirects}
            try:
                approved_addresses = await resolve_public_url(current_url, resolver)
            except UnsafeVerificationURL as exc:
                raise VerificationFetchError("unsafe_url", str(exc), evidence=partial_evidence) from exc
            if pinned_backend:
                parsed = urlsplit(current_url)
                pinned_backend.approve(parsed.hostname or "", parsed.port or (443 if parsed.scheme == "https" else 80), approved_addresses)
            try:
                request = client.build_request("GET", current_url)
                response = await client.send(request, stream=True)
            except httpx.TimeoutException as exc:
                raise VerificationFetchError("timeout", "Source request timed out", evidence=partial_evidence) from exc
            except httpx.TransportError as exc:
                raise VerificationFetchError("transport_error", "Source request failed", evidence=partial_evidence) from exc
            try:
                if response.is_redirect:
                    location = response.headers.get("location", "")
                    if not location:
                        raise VerificationFetchError("invalid_redirect", "Source returned a redirect without a location", response.status_code, partial_evidence)
                    next_url = urljoin(str(response.url), location)
                    redirects.append({"status": response.status_code, "from": current_url, "to": next_url})
                    current_url = next_url
                    continue
                if response.status_code >= 400:
                    raise VerificationFetchError("http_error", f"Source returned HTTP {response.status_code}", response.status_code, partial_evidence)
                content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                if content_type not in {"text/html", "text/plain", "application/xhtml+xml"}:
                    raise VerificationFetchError("unsupported_content", "Source did not return an HTML or text document", response.status_code, partial_evidence)
                content_encoding = response.headers.get("content-encoding", "").strip().lower()
                if content_encoding and content_encoding != "identity":
                    raise VerificationFetchError("unsupported_encoding", "Compressed source documents are not parsed by the verifier", response.status_code, partial_evidence)
                declared_length = response.headers.get("content-length", "")
                if declared_length.isdigit() and int(declared_length) > MAX_RESPONSE_BYTES:
                    raise VerificationFetchError("response_too_large", "Source document exceeded the verification size limit", response.status_code, partial_evidence)
                payload = bytearray()
                async for chunk in response.aiter_bytes():
                    payload.extend(chunk)
                    if len(payload) > MAX_RESPONSE_BYTES:
                        raise VerificationFetchError("response_too_large", "Source document exceeded the verification size limit", response.status_code, partial_evidence)
                encoding = response.encoding or "utf-8"
                return {
                    "requested_url": requested_url,
                    "final_url": str(response.url),
                    "redirects": redirects,
                    "status_code": response.status_code,
                    "content_type": response.headers.get("content-type", ""),
                    "content_length": len(payload),
                    "etag": response.headers.get("etag", ""),
                    "last_modified": response.headers.get("last-modified", ""),
                    "text": bytes(payload).decode(encoding, errors="replace"),
                }
            finally:
                await response.aclose()
    raise VerificationFetchError("too_many_redirects", "Source exceeded the redirect limit", evidence={"requested_url": requested_url, "final_url": current_url, "redirects": redirects})


def _source_classification(opp: dict, fetched: dict[str, Any], changed: bool, today: date) -> str:
    deadline = str(opp.get("deadline") or "")[:10]
    if deadline:
        try:
            if date.fromisoformat(deadline) < today:
                return "expired"
        except ValueError:
            pass
    initial_site = _site_domain(_hostname(fetched["requested_url"]))
    final_site = _site_domain(_hostname(fetched["final_url"]))
    source_type = str(opp.get("source_type") or "").lower()
    if initial_site != final_site or any(label in source_type for label in ("aggregator", "discovery", "search")):
        return "aggregator"
    return "official"


def _prune_verification_history(conn: sqlite3.Connection, opportunity_id: int) -> None:
    conn.execute(
        """DELETE FROM verification_history WHERE opportunity_id=? AND id NOT IN
        (SELECT id FROM verification_history WHERE opportunity_id=? ORDER BY id DESC LIMIT ?)""",
        (opportunity_id, opportunity_id, MAX_HISTORY_ENTRIES_PER_OPPORTUNITY),
    )


def _stale_deadline_reviews(conn: sqlite3.Connection, opp: dict, checked_at: str, actor_user_id: int | None, note: str) -> None:
    sql = "SELECT * FROM opportunity_deadline_reviews WHERE opportunity_id=? AND action='accept'"
    params: list[Any] = [opp["id"]]
    if actor_user_id is not None:
        sql += " AND user_id=?"
        params.append(actor_user_id)
    for review in all_rows(conn, sql, tuple(params)):
        if opp.get("deadline"):
            conn.execute(
                "UPDATE calendar_events SET due_on=?,source='shortlist',notes=?,updated_at=? WHERE user_id=? AND opportunity_id=? AND event_type='submission_deadline' AND source IN ('shortlist','human_verified_deadline')",
                (opp["deadline"], note, checked_at, review["user_id"], opp["id"]),
            )
        else:
            conn.execute("DELETE FROM calendar_events WHERE user_id=? AND opportunity_id=? AND event_type='submission_deadline' AND source IN ('shortlist','human_verified_deadline')", (review["user_id"], opp["id"]))
        conn.execute("UPDATE opportunity_deadline_reviews SET action='stale',reviewed_at=? WHERE id=?", (checked_at, review["id"]))


def _persist_failure(conn: sqlite3.Connection, opp: dict, code: str, note: str, http_status: int | None = None, evidence: dict[str, Any] | None = None, actor_user_id: int | None = None) -> dict[str, Any]:
    checked_at = now_iso()
    evidence = evidence or {}
    requested_url = evidence.get("requested_url") or opp.get("official_url", "")
    final_url = evidence.get("final_url") or ""
    redirects = evidence.get("redirects") or []
    conn.execute(
        """UPDATE opportunities SET last_verified_at=?,verification_status='error',source_classification='inaccessible',
        verification_note=?,deadline_candidate=NULL,deadline_candidate_confidence=NULL,deadline_candidate_evidence='',
        deadline_review_state='needs_review',updated_at=? WHERE id=?""",
        (checked_at, note, checked_at, opp["id"]),
    )
    _stale_deadline_reviews(conn, opp, checked_at, actor_user_id, "Accepted candidate became stale because source verification failed; verify the stored source deadline.")
    conn.execute(
        """INSERT INTO verification_history(opportunity_id,checked_at,status,http_status,note,requested_url,final_url,initial_domain,final_domain,domain_changed,redirect_chain,source_classification,review_state,error_code)
        VALUES(?,?,'error',?,?,?,?,?,?,?,?,'inaccessible',?,?)""",
        (opp["id"], checked_at, http_status, note, requested_url, final_url, _hostname(requested_url), _hostname(final_url),
         1 if final_url and _hostname(requested_url) != _hostname(final_url) else 0, json.dumps(redirects, sort_keys=True), "needs_review", code),
    )
    _prune_verification_history(conn, opp["id"])
    conn.commit()
    return {"ok": False, "error": {"code": code, "message": note}, "source_classification": "inaccessible"}


async def verify_opportunity(
    conn: sqlite3.Connection,
    opp: dict,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Callable[..., Any] = socket.getaddrinfo,
    today: date | None = None,
    actor_user_id: int | None = None,
) -> dict[str, Any]:
    today = today or date.today()
    try:
        fetched = await _fetch_public_page(opp["official_url"], transport=transport, resolver=resolver)
        text = _plain(fetched["text"])
        digest = hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()
        changed = bool(opp.get("source_hash") and opp.get("source_hash") != digest)
        classification = _source_classification(opp, fetched, changed, today)
        candidates = extract_deadline_candidates(text, "official" if classification == "official" else classification, today)
        stored_deadline = str(opp.get("deadline") or "")[:10] or None
        markers = _deadline_markers(stored_deadline)
        deadline_present = (not markers) or any(marker.lower() in text.lower() for marker in markers)
        best = candidates[0] if candidates else None
        if best and stored_deadline == best["date"]:
            review_state = "confirmed"
        elif best:
            review_state = "pending"
        elif stored_deadline and not deadline_present:
            review_state = "needs_review"
        else:
            review_state = opp.get("deadline_review_state") or "none"
        status = "changed" if changed else "verified"
        domain_changed = _hostname(fetched["requested_url"]) != _hostname(fetched["final_url"])
        note_parts = [f"Source classified as {classification}."]
        if changed:
            note_parts.append("Source content changed since the previous check.")
        note_parts.append("Stored deadline text found on page." if deadline_present else "Stored deadline was not found; human review is required.")
        if best and stored_deadline != best["date"]:
            note_parts.append(f"Candidate deadline {best['date']} requires human review and was not applied automatically.")
        note = " ".join(note_parts)
        checked_at = now_iso()
        conn.execute(
            """UPDATE opportunities SET source_hash=?,last_verified_at=?,verification_status=?,verification_note=?,source_classification=?,
            verification_final_url=?,deadline_candidate=?,deadline_candidate_confidence=?,deadline_candidate_evidence=?,deadline_review_state=?,updated_at=? WHERE id=?""",
            (digest, checked_at, status, note, classification, fetched["final_url"], best["date"] if best else None, best["confidence"] if best else None, best["evidence"] if best else "", review_state, checked_at, opp["id"]),
        )
        conn.execute(
            """INSERT INTO verification_history(opportunity_id,checked_at,status,content_hash,deadline_present,http_status,note,
            requested_url,final_url,initial_domain,final_domain,domain_changed,redirect_chain,content_type,content_length,etag,last_modified,
            source_classification,deadline_candidates,extraction_evidence,extraction_confidence,review_state,error_code)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (opp["id"], checked_at, status, digest, 1 if deadline_present else 0, fetched["status_code"], note,
             fetched["requested_url"], fetched["final_url"], _hostname(fetched["requested_url"]), _hostname(fetched["final_url"]), 1 if domain_changed else 0,
             json.dumps(fetched["redirects"], sort_keys=True), fetched["content_type"], fetched["content_length"], fetched["etag"], fetched["last_modified"],
             classification, json.dumps(candidates, sort_keys=True), "[]",
             best["confidence"] if best else None, review_state, ""),
        )
        stale_sql = "SELECT * FROM opportunity_deadline_reviews WHERE opportunity_id=? AND action='accept'"
        stale_params: list[Any] = [opp["id"]]
        if actor_user_id is not None:
            stale_sql += " AND user_id=?"
            stale_params.append(actor_user_id)
        reviews = all_rows(conn, stale_sql, tuple(stale_params))
        stale_reviews = [review for review in reviews if (
            review["candidate_deadline"] != (best["date"] if best else "")
            or review.get("source_hash", "") != digest
            or review.get("final_url", "") != fetched["final_url"]
        )]
        for review in stale_reviews:
            if opp.get("deadline"):
                conn.execute(
                    "UPDATE calendar_events SET due_on=?,source='shortlist',notes='Accepted candidate became stale after source verification; verify the stored source deadline.',updated_at=? WHERE user_id=? AND opportunity_id=? AND event_type='submission_deadline' AND source IN ('shortlist','human_verified_deadline')",
                    (opp["deadline"], checked_at, review["user_id"], opp["id"]),
                )
            else:
                conn.execute("DELETE FROM calendar_events WHERE user_id=? AND opportunity_id=? AND event_type='submission_deadline' AND source IN ('shortlist','human_verified_deadline')", (review["user_id"], opp["id"]))
            conn.execute("UPDATE opportunity_deadline_reviews SET action='stale',reviewed_at=? WHERE id=?", (checked_at, review["id"]))
        _prune_verification_history(conn, opp["id"])
        conn.commit()
        return {
            "ok": True,
            "changed": changed,
            "deadline_present": deadline_present,
            "deadline_candidate": best,
            "review_state": review_state,
            "source_classification": classification,
            "status_code": fetched["status_code"],
            "final_url": fetched["final_url"],
            "domain_changed": domain_changed,
        }
    except UnsafeVerificationURL as exc:
        return _persist_failure(conn, opp, "unsafe_url", str(exc), actor_user_id=actor_user_id)
    except VerificationFetchError as exc:
        return _persist_failure(conn, opp, exc.code, str(exc), exc.http_status, exc.evidence, actor_user_id)
    except Exception:
        return _persist_failure(conn, opp, "verification_error", "Verification failed safely; human review is required", actor_user_id=actor_user_id)


def apply_user_deadline_review(opp: dict, review: dict | None = None) -> dict:
    item = dict(opp)
    item["source_deadline"] = opp.get("deadline")
    item["effective_deadline"] = opp.get("deadline")
    evidence_matches = bool(review) and (
        review.get("source_hash", "") == (opp.get("source_hash") or "")
        and review.get("final_url", "") == (opp.get("verification_final_url") or "")
    )
    if review and evidence_matches and review["action"] in {"accept", "reject"} and review["candidate_deadline"] == opp.get("deadline_candidate"):
        item["deadline_review_state"] = "accepted" if review["action"] == "accept" else "rejected"
        item["user_deadline_review"] = review
        if review["action"] == "accept":
            item["deadline"] = review["candidate_deadline"]
            item["effective_deadline"] = review["candidate_deadline"]
    else:
        item["user_deadline_review"] = None
    return item


def review_deadline_candidate(
    conn: sqlite3.Connection,
    user_id: int,
    opportunity_id: int,
    candidate: str,
    action: str,
) -> dict:
    action = action.strip().lower()
    if action not in {"accept", "reject"}:
        raise DeadlineReviewError(400, "Action must be accept or reject")
    try:
        date.fromisoformat(candidate)
    except ValueError as exc:
        raise DeadlineReviewError(409, "Deadline candidate is invalid") from exc
    if isinstance(conn, sqlite3.Connection):
        conn.execute("BEGIN IMMEDIATE")
        opp = one(conn, "SELECT * FROM opportunities WHERE id=? AND (owner_user_id IS NULL OR owner_user_id=?)", (opportunity_id, user_id))
    else:
        opp = one(conn, "SELECT * FROM opportunities WHERE id=? AND (owner_user_id IS NULL OR owner_user_id=?) FOR UPDATE", (opportunity_id, user_id))
    if not opp:
        conn.rollback()
        raise DeadlineReviewError(404, "Opportunity not found")
    if opp.get("verification_status") == "error" or opp.get("source_classification") == "inaccessible":
        conn.rollback()
        raise DeadlineReviewError(409, "Latest source verification failed; verify the source before reviewing a deadline")
    current_candidate = opp.get("deadline_candidate")
    if not current_candidate:
        conn.rollback()
        raise DeadlineReviewError(409, "No extracted deadline candidate is awaiting review")
    if candidate != current_candidate:
        conn.rollback()
        raise DeadlineReviewError(409, "Deadline evidence changed; review the latest candidate")
    now = now_iso()
    note = (
        f"Researcher accepted candidate deadline {candidate}; shared source evidence was not modified."
        if action == "accept"
        else f"Researcher rejected candidate deadline {candidate}; stored source deadline was not modified."
    )
    conn.execute(
        """INSERT INTO opportunity_deadline_reviews(user_id,opportunity_id,candidate_deadline,action,evidence,confidence,source_hash,final_url,source_classification,reviewed_at)
        VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id,opportunity_id) DO UPDATE SET
        candidate_deadline=excluded.candidate_deadline,action=excluded.action,evidence=excluded.evidence,
        confidence=excluded.confidence,source_hash=excluded.source_hash,final_url=excluded.final_url,
        source_classification=excluded.source_classification,reviewed_at=excluded.reviewed_at""",
        (user_id, opportunity_id, candidate, action, opp.get("deadline_candidate_evidence", ""), opp.get("deadline_candidate_confidence"),
         opp.get("source_hash", ""), opp.get("verification_final_url", ""), opp.get("source_classification", "unknown"), now),
    )
    if action == "accept":
        conn.execute(
            """UPDATE calendar_events SET due_on=?,source='human_verified_deadline',
            notes='Deadline accepted from retained source evidence by this researcher.',updated_at=?
            WHERE user_id=? AND opportunity_id=? AND event_type='submission_deadline' AND source IN ('shortlist','human_verified_deadline')""",
            (candidate, now, user_id, opportunity_id),
        )
    elif opp.get("deadline"):
        conn.execute(
            """UPDATE calendar_events SET due_on=?,source='shortlist',
            notes='Candidate deadline rejected; verify the stored official-source deadline before acting.',updated_at=?
            WHERE user_id=? AND opportunity_id=? AND event_type='submission_deadline' AND source IN ('shortlist','human_verified_deadline')""",
            (opp["deadline"], now, user_id, opportunity_id),
        )
    else:
        conn.execute("DELETE FROM calendar_events WHERE user_id=? AND opportunity_id=? AND event_type='submission_deadline' AND source IN ('shortlist','human_verified_deadline')", (user_id, opportunity_id))
    conn.execute(
        """INSERT INTO verification_history(opportunity_id,user_id,checked_at,status,note,requested_url,final_url,
        initial_domain,final_domain,source_classification,deadline_candidates,extraction_evidence,
        extraction_confidence,review_state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (opportunity_id, user_id, now, f"human_{action}ed", note, opp.get("official_url", ""), opp.get("verification_final_url", ""),
         _hostname(opp.get("official_url", "")), _hostname(opp.get("verification_final_url", "")), opp.get("source_classification", "unknown"),
         json.dumps([{"date": candidate, "confidence": opp.get("deadline_candidate_confidence")}]),
         json.dumps([opp.get("deadline_candidate_evidence", "")]), opp.get("deadline_candidate_confidence"),
         "accepted" if action == "accept" else "rejected"),
    )
    _prune_verification_history(conn, opportunity_id)
    conn.commit()
    review = one(conn, "SELECT * FROM opportunity_deadline_reviews WHERE user_id=? AND opportunity_id=?", (user_id, opportunity_id))
    return apply_user_deadline_review(opp, review)


async def verify_all(conn: sqlite3.Connection, user_id: int | None = None) -> dict:
    started = now_iso()
    cur = conn.execute("INSERT INTO agent_runs(user_id,agent,status,summary,detail,started_at) VALUES(?,'Opportunity Verifier','running','Scheduled official-source verification','',?)", (user_id, started))
    run_id = cur.lastrowid
    conn.commit()
    opps = all_rows(conn, "SELECT * FROM opportunities" if user_id is None else "SELECT * FROM opportunities WHERE owner_user_id=?", () if user_id is None else (user_id,))
    changed_ids: list[int] = []
    errors = 0
    semaphore = asyncio.Semaphore(MAX_VERIFY_CONCURRENCY)
    async def bounded_verify(opp):
        async with semaphore:
            return await verify_opportunity(conn, opp, actor_user_id=user_id)
    results = await asyncio.gather(*(bounded_verify(opp) for opp in opps))
    for opp,result in zip(opps,results):
        if result.get("changed"):
            changed_ids.append(opp["id"])
        if not result.get("ok"):
            errors += 1
    for opportunity_id in changed_ids:
        for shortlist in all_rows(conn, "SELECT * FROM shortlists WHERE opportunity_id=?", (opportunity_id,)):
            existing = one(conn, "SELECT id FROM notifications WHERE user_id=? AND related_opportunity_id=? AND kind='source_changed' AND read=0", (shortlist["user_id"], opportunity_id))
            if not existing:
                opp = one(conn, "SELECT * FROM opportunities WHERE id=?", (opportunity_id,))
                conn.execute("INSERT INTO notifications(user_id,kind,title,message,read,related_opportunity_id,created_at) VALUES(?,?,?,?,0,?,?)", (shortlist["user_id"], "source_changed", "CFP source changed", f"The official source for {opp['title']} changed. Re-check it before acting.", opportunity_id, now_iso()))
    summary = f"Verified {len(opps)} sources; {len(changed_ids)} changed; {errors} errors"
    conn.execute("UPDATE agent_runs SET status='completed',summary=?,finished_at=? WHERE id=?", (summary, now_iso(), run_id))
    conn.commit()
    return {"verified": len(opps), "changed": len(changed_ids), "errors": errors}
