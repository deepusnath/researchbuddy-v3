from __future__ import annotations

from collections import Counter
from typing import Any

import httpx

from ..auth import now_iso
from ..config import settings
from .bibliography import canonical_doi, deduplicate_records, publication_year
from .provider_http import ProviderError, get_json, malformed


UA = "ResearchBuddyOS/3.2 (+https://github.com/deepusnath/researchbuddy-v3)"
MAX_RESULTS = 200


def _limit(rows: int) -> int:
    return min(max(int(rows), 1), MAX_RESULTS)


def _text(value: Any) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def _first(value: Any) -> Any:
    return value[0] if isinstance(value, list) and value else None


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _authors(values: Any, *, display_key: str | None = None) -> list[str] | None:
    if not isinstance(values, list):
        return None
    names = []
    for author in values:
        if isinstance(author, str):
            name = _text(author)
        elif isinstance(author, dict) and display_key:
            name = _text(author.get(display_key))
        elif isinstance(author, dict):
            name = _text(" ".join(filter(None, [_text(author.get("given")), _text(author.get("family"))])))
        else:
            name = None
        if name:
            names.append(name)
    return names or None


def _record(provider: str, provider_id: Any, raw: dict[str, Any], **fields: Any) -> dict[str, Any]:
    return {
        "provider": provider,
        "id": _text(provider_id),
        **fields,
        "provenance": {
            "provider": provider,
            "provider_record_id": _text(provider_id),
            "retrieved_at": now_iso() + "Z",
            "claim_status": "provider_metadata",
        },
        "raw_payload": raw,
        "evidence_status": "metadata_only",
    }


def _crossref_item(raw: dict[str, Any]) -> dict[str, Any]:
    date_parts = (_mapping(raw.get("published")).get("date-parts") or [])
    first_parts = _first(date_parts)
    year = publication_year(_first(first_parts) if isinstance(first_parts, list) else None)
    return _record(
        "Crossref",
        raw.get("DOI"),
        raw,
        doi=canonical_doi(raw.get("DOI")),
        title=_text(_first(raw.get("title"))),
        authors=_authors(raw.get("author")),
        venue=_text(_first(raw.get("container-title"))),
        year=year,
        citation_count=_count(raw.get("is-referenced-by-count")),
        url=_text(raw.get("URL")),
        type=_text(raw.get("type")),
    )


def _openalex_item(raw: dict[str, Any]) -> dict[str, Any]:
    location = _mapping(raw.get("primary_location"))
    source = _mapping(location.get("source"))
    authorships = raw.get("authorships") if isinstance(raw.get("authorships"), list) else []
    authors = [_text(_mapping(entry.get("author")).get("display_name")) for entry in authorships if isinstance(entry, dict)]
    return _record(
        "OpenAlex",
        raw.get("id"),
        raw,
        doi=canonical_doi(raw.get("doi")),
        title=_text(raw.get("display_name")),
        authors=[name for name in authors if name] or None,
        venue=_text(source.get("display_name")),
        year=publication_year(raw.get("publication_year")),
        citation_count=_count(raw.get("cited_by_count")),
        url=_text(location.get("landing_page_url")),
        type=_text(raw.get("type")),
    )


def _semantic_item(raw: dict[str, Any]) -> dict[str, Any]:
    external_ids = _mapping(raw.get("externalIds"))
    publication_types = raw.get("publicationTypes")
    item_type = ", ".join(value for value in publication_types if isinstance(value, str)) if isinstance(publication_types, list) else None
    return _record(
        "Semantic Scholar",
        raw.get("paperId"),
        raw,
        doi=canonical_doi(external_ids.get("DOI")),
        title=_text(raw.get("title")),
        authors=_authors(raw.get("authors"), display_key="name"),
        venue=_text(raw.get("venue")),
        year=publication_year(raw.get("year")),
        citation_count=_count(raw.get("citationCount")),
        url=_text(raw.get("url")),
        type=_text(item_type),
    )


async def search_crossref(query: str, rows: int = 12, *, client: httpx.AsyncClient | None = None) -> list[dict[str, Any]]:
    target = _limit(rows)
    cursor = "*"
    output = []
    while len(output) < target:
        page_size = min(100, target - len(output))
        params = {
            "query.bibliographic": query,
            "rows": page_size,
            "cursor": cursor,
            "select": "DOI,title,author,container-title,published,is-referenced-by-count,URL,type",
        }
        if settings.crossref_mailto:
            params["mailto"] = settings.crossref_mailto
        payload = await get_json("Crossref", "https://api.crossref.org/works", params=params, headers={"User-Agent": UA}, client=client)
        message = payload.get("message") if isinstance(payload, dict) else None
        items = message.get("items") if isinstance(message, dict) else None
        if not isinstance(items, list):
            raise malformed("Crossref")
        if any(not isinstance(item, dict) for item in items):
            raise malformed("Crossref", "Work item is not an object")
        output.extend(_crossref_item(item) for item in items)
        next_cursor = message.get("next-cursor")
        if not items or not isinstance(next_cursor, str) or next_cursor == cursor:
            break
        cursor = next_cursor
    return output[:target]


async def search_openalex(query: str, rows: int = 12, *, client: httpx.AsyncClient | None = None) -> list[dict[str, Any]]:
    target = _limit(rows)
    cursor = "*"
    output = []
    while len(output) < target:
        params = {"search": query, "per_page": min(100, target - len(output)), "cursor": cursor}
        if settings.openalex_api_key:
            params["api_key"] = settings.openalex_api_key
        payload = await get_json("OpenAlex", "https://api.openalex.org/works", params=params, headers={"User-Agent": UA}, client=client)
        items = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            raise malformed("OpenAlex")
        if any(not isinstance(item, dict) for item in items):
            raise malformed("OpenAlex", "Work item is not an object")
        output.extend(_openalex_item(item) for item in items)
        meta = payload.get("meta") or {}
        next_cursor = meta.get("next_cursor") if isinstance(meta, dict) else None
        if not items or not isinstance(next_cursor, str) or next_cursor == cursor:
            break
        cursor = next_cursor
    return output[:target]


async def search_semantic_scholar(query: str, rows: int = 12, *, client: httpx.AsyncClient | None = None) -> list[dict[str, Any]]:
    target = _limit(rows)
    headers = {"User-Agent": UA}
    if settings.semantic_scholar_api_key:
        headers["x-api-key"] = settings.semantic_scholar_api_key
    offset = 0
    output = []
    while len(output) < target:
        params = {
            "query": query,
            "limit": min(100, target - len(output)),
            "offset": offset,
            "fields": "title,authors,year,venue,url,citationCount,publicationTypes,externalIds",
        }
        payload = await get_json(
            "Semantic Scholar",
            "https://api.semanticscholar.org/graph/v1/paper/search",
            params=params,
            headers=headers,
            client=client,
        )
        items = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            raise malformed("Semantic Scholar")
        if any(not isinstance(item, dict) for item in items):
            raise malformed("Semantic Scholar", "Paper item is not an object")
        output.extend(_semantic_item(item) for item in items)
        if not items or len(items) < params["limit"]:
            break
        offset += len(items)
    return output[:target]


async def search_all(query: str, rows: int = 12, *, clients: dict[str, httpx.AsyncClient] | None = None) -> dict[str, Any]:
    clients = clients or {}
    functions = {
        "crossref": ("Crossref", search_crossref),
        "openalex": ("OpenAlex", search_openalex),
        "semantic_scholar": ("Semantic Scholar", search_semantic_scholar),
    }
    providers = {}
    combined = []
    for key, (label, function) in functions.items():
        try:
            items = await function(query, rows, client=clients.get(key))
            providers[key] = {"items": items, "error": None}
            combined.extend(items)
        except ProviderError as exc:
            providers[key] = {"items": [], "error": exc.as_dict()}
    return {"providers": providers, "deduplication": deduplicate_records(combined)}


async def journal_radar(query: str) -> list[dict[str, Any]]:
    works = await search_crossref(query, rows=40)
    counts = Counter(work["venue"] for work in works if work.get("venue"))
    return [
        {"journal": name, "matching_recent_records": count, "evidence": "Crossref provider metadata matching the project query"}
        for name, count in counts.most_common(12)
    ]
