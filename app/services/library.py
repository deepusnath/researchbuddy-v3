from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from typing import Any

import httpx

from ..auth import now_iso
from ..db import all_rows, one
from .bibliography import canonical_doi, normalized_title, publication_year
from .provider_http import get_json, malformed


ORCID_RE = re.compile(r"^(?:https?://orcid\.org/)?(\d{4}-\d{4}-\d{4}-\d{3}[\dX])$", re.I)


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def canonical_orcid(value: str) -> str:
    match = ORCID_RE.match((value or "").strip())
    if not match:
        raise ValueError("Invalid ORCID iD format")
    return match.group(1).upper()


def _authors(value: Any) -> str:
    if isinstance(value, list):
        names = []
        for author in value:
            if isinstance(author, str):
                name = author.strip()
            elif isinstance(author, dict):
                name = str(author.get("name") or " ".join(filter(None, [author.get("given"), author.get("family")]))).strip()
            else:
                name = ""
            if name:
                names.append(name)
        return "; ".join(names)
    return str(value or "").strip()


def _external_id(item: dict[str, Any], provider: str, title: str, year: int | None, doi: str | None) -> str:
    value = str(item.get("id") or item.get("external_id") or doi or item.get("url") or "").strip()
    if value:
        return value
    fingerprint = hashlib.sha256(f"{provider}|{normalized_title(title)}|{year}".encode()).hexdigest()[:24]
    return f"unidentified:{fingerprint}"


def _source_rows(conn: sqlite3.Connection, literature_item_id: int) -> list[dict[str, Any]]:
    return all_rows(
        conn,
        "SELECT provider,external_id,doi,raw_payload,retrieved_at FROM literature_sources WHERE literature_item_id=? ORDER BY provider,external_id",
        (literature_item_id,),
    )


def save_item(conn: sqlite3.Connection, user_id: int, item: dict[str, Any], project_id: int | None = None) -> dict[str, Any]:
    provider = str(item.get("provider") or "manual").strip() or "manual"
    title = str(item.get("title") or "").strip()
    if not title:
        raise ValueError("Literature title is required; missing provider titles are not invented")
    doi = canonical_doi(item.get("doi"))
    year = publication_year(item.get("year") or item.get("publication_year"))
    external_id = _external_id(item, provider, title, year, doi)
    now = now_iso()

    source_match = one(
        conn,
        """SELECT li.* FROM literature_items li JOIN literature_sources ls ON ls.literature_item_id=li.id
        WHERE li.user_id=? AND lower(ls.provider)=lower(?) AND lower(ls.external_id)=lower(?) LIMIT 1""",
        (user_id, provider, external_id),
    )
    legacy_match = one(
        conn,
        "SELECT * FROM literature_items WHERE user_id=? AND lower(provider)=lower(?) AND lower(external_id)=lower(?)",
        (user_id, provider, external_id),
    )
    doi_match = one(conn, "SELECT * FROM literature_items WHERE user_id=? AND lower(doi)=? LIMIT 1", (user_id, doi)) if doi else None
    existing = source_match or legacy_match or doi_match
    match_reason = "provider_id" if source_match or legacy_match else "doi" if doi_match else None

    authors = _authors(item.get("authors"))
    citation = item.get("citation_count")
    citation = citation if isinstance(citation, int) and not isinstance(citation, bool) and citation >= 0 else None
    incoming = {
        "project_id": project_id,
        "doi": doi or "",
        "title": title,
        "authors": authors,
        "abstract": str(item.get("abstract") or "").strip(),
        "venue": str(item.get("venue") or "").strip(),
        "publication_year": year,
        "citation_count": citation,
        "item_type": str(item.get("type") or item.get("item_type") or "").strip(),
        "url": str(item.get("url") or "").strip(),
        "evidence_status": str(item.get("evidence_status") or "metadata_only").strip(),
    }
    canonical_payload = json.dumps(item, sort_keys=True, default=str)

    if existing:
        refresh = match_reason == "provider_id"
        merged = {}
        for field, value in incoming.items():
            if field == "project_id":
                merged[field] = value or existing.get(field)
            elif refresh and value not in (None, ""):
                merged[field] = value
            else:
                merged[field] = existing.get(field) if existing.get(field) not in (None, "") else value
        source_payload = canonical_payload if refresh else existing["source_payload"]
        conn.execute(
            """UPDATE literature_items SET project_id=?,doi=?,title=?,authors=?,abstract=?,venue=?,publication_year=?,
            citation_count=?,item_type=?,url=?,evidence_status=?,source_payload=?,updated_at=? WHERE id=?""",
            (
                merged["project_id"], merged["doi"], merged["title"], merged["authors"], merged["abstract"], merged["venue"],
                merged["publication_year"], merged["citation_count"], merged["item_type"], merged["url"],
                merged["evidence_status"], source_payload, now, existing["id"],
            ),
        )
        literature_item_id = existing["id"]
    else:
        cursor = conn.execute(
            """INSERT INTO literature_items(user_id,project_id,provider,external_id,doi,title,authors,abstract,venue,
            publication_year,citation_count,item_type,url,tags,notes,evidence_status,source_payload,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                user_id, project_id, provider, external_id, incoming["doi"], title, authors, incoming["abstract"], incoming["venue"],
                year, citation, incoming["item_type"], incoming["url"], str(item.get("tags") or ""), str(item.get("notes") or ""),
                incoming["evidence_status"], canonical_payload, now, now,
            ),
        )
        literature_item_id = cursor.lastrowid

    raw_payload = item.get("raw_payload", item.get("source_payload", item))
    retrieved_at = ((item.get("provenance") or {}).get("retrieved_at") if isinstance(item.get("provenance"), dict) else None) or now
    conn.execute(
        """INSERT INTO literature_sources(literature_item_id,provider,external_id,doi,raw_payload,retrieved_at)
        VALUES(?,?,?,?,?,?) ON CONFLICT(literature_item_id,provider,external_id) DO UPDATE SET
        doi=excluded.doi,raw_payload=excluded.raw_payload,retrieved_at=excluded.retrieved_at""",
        (literature_item_id, provider, external_id, doi or "", json.dumps(raw_payload, sort_keys=True, default=str), retrieved_at),
    )
    conn.commit()

    possible_duplicates = []
    normalized = normalized_title(title)
    if normalized and year:
        for candidate in all_rows(conn, "SELECT id,title,publication_year,doi FROM literature_items WHERE user_id=? AND id!=?", (user_id, literature_item_id)):
            if normalized_title(candidate["title"]) == normalized and publication_year(candidate["publication_year"]) == year:
                conflicting_doi = bool(doi and candidate.get("doi") and canonical_doi(candidate["doi"]) != doi)
                possible_duplicates.append({"id": candidate["id"], "conflicting_doi": conflicting_doi})

    saved = one(conn, "SELECT * FROM literature_items WHERE id=? AND user_id=?", (literature_item_id, user_id))
    saved["sources"] = _source_rows(conn, literature_item_id)
    saved["deduplication"] = {"matched_by": match_reason, "possible_duplicates": possible_duplicates}
    return saved


async def fetch_orcid_works(orcid: str, *, client: httpx.AsyncClient | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    oid = canonical_orcid(orcid)
    headers = {"Accept": "application/vnd.orcid+json", "User-Agent": "ResearchBuddyOS/3.2"}
    person = await get_json("ORCID", f"https://pub.orcid.org/v3.0/{oid}/person", headers=headers, client=client)
    works = await get_json("ORCID", f"https://pub.orcid.org/v3.0/{oid}/works", headers=headers, client=client)
    if not isinstance(person, dict) or not isinstance(works, dict) or not isinstance(works.get("group", []), list):
        raise malformed("ORCID")
    name = _mapping(person.get("name"))
    given = _mapping(name.get("given-names")).get("value")
    family = _mapping(name.get("family-name")).get("value")
    profile = {"orcid": oid, "name": " ".join(filter(None, [given, family])) or None}
    items = []
    for group in works.get("group", []):
        summaries = group.get("work-summary") if isinstance(group, dict) else None
        if not isinstance(summaries, list) or not summaries or not isinstance(summaries[0], dict):
            continue
        work = summaries[0]
        external_values = _mapping(work.get("external-ids")).get("external-id", [])
        if not isinstance(external_values, list):
            external_values = []
        external_ids = {
            entry.get("external-id-type"): entry.get("external-id-value")
            for entry in external_values
            if isinstance(entry, dict) and entry.get("external-id-type")
        }
        doi = canonical_doi(external_ids.get("doi"))
        year = publication_year(_mapping(_mapping(work.get("publication-date")).get("year")).get("value"))
        provider_id = str(work.get("put-code") or doi or "").strip() or None
        title = _mapping(_mapping(work.get("title")).get("title")).get("value")
        items.append(
            {
                "provider": "ORCID",
                "id": provider_id,
                "doi": doi,
                "title": str(title).strip() if title else None,
                "venue": _mapping(work.get("journal-title")).get("value"),
                "year": year,
                "type": work.get("type"),
                "url": _mapping(work.get("url")).get("value"),
                "evidence_status": "orcid_asserted",
                "provenance": {
                    "provider": "ORCID",
                    "provider_record_id": provider_id,
                    "orcid": oid,
                    "retrieved_at": now_iso() + "Z",
                    "claim_status": "researcher_asserted_metadata",
                },
                "raw_payload": work,
            }
        )
    return profile, items


async def import_orcid(conn: sqlite3.Connection, user_id: int, orcid: str, project_id: int | None = None) -> dict[str, Any]:
    profile, items = await fetch_orcid_works(orcid)
    saved = [save_item(conn, user_id, item, project_id) for item in items if item.get("title")]
    conn.execute("UPDATE research_profiles SET orcid=?,updated_at=? WHERE user_id=?", (profile["orcid"], now_iso(), user_id))
    conn.commit()
    return {
        "profile": profile,
        "imported": len(saved),
        "items": saved,
        "integrity_note": "Imported bibliographic claims retain their public ORCID payload and are not independently validated.",
    }
