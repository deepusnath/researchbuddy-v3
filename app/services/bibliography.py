from __future__ import annotations

import copy
import hashlib
import re
import unicodedata
from typing import Any


DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$", re.I)


def canonical_doi(value: Any) -> str | None:
    text = str(value or "").strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "http://dx.doi.org/", "doi:"):
        if text.lower().startswith(prefix):
            text = text[len(prefix) :].strip()
            break
    return text.lower() if DOI_RE.match(text) else None


def normalized_title(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    folded = unicodedata.normalize("NFKD", text).casefold()
    words = re.findall(r"[a-z0-9]+", folded)
    return " ".join(words) or None


def publication_year(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        year = int(value)
    except (TypeError, ValueError):
        return None
    return year if 1000 <= year <= 2200 else None


def _certain_keys(item: dict[str, Any]) -> list[tuple[str, str]]:
    keys: list[tuple[str, str]] = []
    doi = canonical_doi(item.get("doi"))
    if doi:
        keys.append(("doi", doi))
    provider = str(item.get("provider") or "").strip().casefold()
    external_id = str(item.get("id") or item.get("external_id") or "").strip().casefold()
    if provider and external_id:
        keys.append(("provider_id", f"{provider}:{external_id}"))
    return keys


def deduplicate_records(items: list[dict[str, Any]]) -> dict[str, Any]:
    unique: list[dict[str, Any]] = []
    seen: dict[tuple[str, str], int] = {}
    collapsed = 0
    for source in items:
        item = copy.deepcopy(source)
        keys = _certain_keys(item)
        match = next((seen[key] for key in keys if key in seen), None)
        if match is not None:
            canonical = unique[match]
            canonical.setdefault("duplicate_sources", []).append(
                {
                    "provider": item.get("provider"),
                    "id": item.get("id") or item.get("external_id"),
                    "doi": canonical_doi(item.get("doi")),
                    "provenance": item.get("provenance"),
                    "raw_payload": item.get("raw_payload"),
                }
            )
            collapsed += 1
            for key in keys:
                seen[key] = match
            continue
        index = len(unique)
        unique.append(item)
        for key in keys:
            seen[key] = index

    title_year_groups: dict[tuple[str, int], list[int]] = {}
    for index, item in enumerate(unique):
        title = normalized_title(item.get("title"))
        year = publication_year(item.get("year") or item.get("publication_year"))
        if title and year:
            title_year_groups.setdefault((title, year), []).append(index)

    possible_duplicates = []
    for (title, year), indices in title_year_groups.items():
        if len(indices) < 2:
            continue
        group_id = hashlib.sha256(f"{title}|{year}".encode()).hexdigest()[:16]
        members = []
        for index in indices:
            unique[index]["possible_duplicate_group"] = group_id
            members.append(
                {
                    "index": index,
                    "provider": unique[index].get("provider"),
                    "id": unique[index].get("id") or unique[index].get("external_id"),
                }
            )
        possible_duplicates.append({"group": group_id, "normalized_title": title, "year": year, "members": members})

    return {"items": unique, "collapsed_exact_duplicates": collapsed, "possible_duplicates": possible_duplicates}
