import asyncio

import httpx
import pytest

from app.services.bibliography import deduplicate_records
from app.services.provider_http import ProviderError, ProviderPolicy, clear_provider_cache, get_json
from app.services.scholarly import search_crossref, search_openalex


NO_WAIT = ProviderPolicy(attempts=3, backoff_seconds=0, cache_ttl_seconds=0)


def run(coroutine):
    return asyncio.run(coroutine)


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_provider_retries_429_and_honors_bounded_attempts():
    clear_provider_cache()
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(429 if calls < 3 else 200, json={"ok": True}, request=request)

    async def scenario():
        async with client(handler) as mocked:
            return await get_json("Crossref", "https://example.test", client=mocked, policy=NO_WAIT)

    assert run(scenario()) == {"ok": True}
    assert calls == 3


def test_provider_retries_5xx_then_normalizes_outage():
    clear_provider_cache()
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(503, request=request)

    async def scenario():
        async with client(handler) as mocked:
            return await get_json("OpenAlex", "https://example.test", client=mocked, policy=NO_WAIT)

    with pytest.raises(ProviderError) as raised:
        run(scenario())
    assert raised.value.code == "unavailable" and raised.value.retryable
    assert calls == 3


def test_provider_retries_timeout_and_never_leaks_transport_detail():
    clear_provider_cache()
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("private upstream detail", request=request)

    async def scenario():
        async with client(handler) as mocked:
            return await get_json("Semantic Scholar", "https://example.test", client=mocked, policy=NO_WAIT)

    with pytest.raises(ProviderError) as raised:
        run(scenario())
    assert raised.value.code == "timeout"
    assert raised.value.public_message() == "Semantic Scholar is temporarily unavailable"
    assert calls == 3


def test_malformed_json_is_normalized_without_retry():
    clear_provider_cache()
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, content=b"not-json", request=request)

    async def scenario():
        async with client(handler) as mocked:
            return await get_json("ORCID", "https://example.test", client=mocked, policy=NO_WAIT)

    with pytest.raises(ProviderError) as raised:
        run(scenario())
    assert raised.value.code == "malformed_response"
    assert calls == 1


def test_short_lived_success_cache_avoids_duplicate_provider_calls():
    clear_provider_cache()
    calls = 0
    policy = ProviderPolicy(attempts=1, backoff_seconds=0, cache_ttl_seconds=60)

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"value": calls}, request=request)

    async def scenario():
        async with client(handler) as mocked:
            first = await get_json("Crossref", "https://example.test", params={"q": "grounded"}, client=mocked, policy=policy)
            second = await get_json("Crossref", "https://example.test", params={"q": "grounded"}, client=mocked, policy=policy)
            return first, second

    assert run(scenario()) == ({"value": 1}, {"value": 1})
    assert calls == 1


def test_crossref_paginates_and_preserves_raw_missing_metadata():
    clear_provider_cache()
    calls = []

    def handler(request):
        cursor = request.url.params.get("cursor")
        calls.append(cursor)
        if cursor == "*":
            item = {"DOI": "10.1000/first", "title": ["First grounded work"]}
            payload = {"message": {"items": [item], "next-cursor": "page-2"}}
        else:
            item = {"DOI": "10.1000/second", "title": ["Second grounded work"], "is-referenced-by-count": 0}
            payload = {"message": {"items": [item]}}
        return httpx.Response(200, json=payload, request=request)

    async def scenario():
        async with client(handler) as mocked:
            return await search_crossref("research integrity", rows=2, client=mocked)

    items = run(scenario())
    assert calls == ["*", "page-2"]
    assert len(items) == 2
    assert items[0]["venue"] is None and items[0]["year"] is None and items[0]["citation_count"] is None
    assert items[0]["raw_payload"]["DOI"] == "10.1000/first"
    assert items[1]["citation_count"] == 0


def test_openalex_cursor_pagination_is_bounded():
    clear_provider_cache()
    calls = []

    def handler(request):
        cursor = request.url.params.get("cursor")
        calls.append(cursor)
        number = 1 if cursor == "*" else 2
        payload = {
            "results": [{"id": f"W{number}", "display_name": f"Work {number}"}],
            "meta": {"next_cursor": "second" if cursor == "*" else None},
        }
        return httpx.Response(200, json=payload, request=request)

    async def scenario():
        async with client(handler) as mocked:
            return await search_openalex("grounded", rows=2, client=mocked)

    assert [item["id"] for item in run(scenario())] == ["W1", "W2"]
    assert calls == ["*", "second"]


def test_adapter_rejects_malformed_response_shape():
    clear_provider_cache()

    def handler(request):
        return httpx.Response(200, json={"message": {"items": "not-a-list"}}, request=request)

    async def scenario():
        async with client(handler) as mocked:
            return await search_crossref("grounded", client=mocked)

    with pytest.raises(ProviderError) as raised:
        run(scenario())
    assert raised.value.code == "malformed_response"


def test_exact_duplicates_collapse_but_uncertain_title_year_matches_remain():
    exact = [
        {"provider": "Crossref", "id": "10.1000/same", "doi": "10.1000/same", "title": "Same Work", "year": 2026, "raw_payload": {"source": 1}},
        {"provider": "OpenAlex", "id": "W1", "doi": "https://doi.org/10.1000/SAME", "title": "Same work", "year": 2026, "raw_payload": {"source": 2}},
    ]
    result = deduplicate_records(exact)
    assert len(result["items"]) == 1 and result["collapsed_exact_duplicates"] == 1
    assert result["items"][0]["duplicate_sources"][0]["raw_payload"] == {"source": 2}

    uncertain = [
        {"provider": "Crossref", "id": "A", "doi": "10.1000/a", "title": "Shared title", "year": 2025},
        {"provider": "OpenAlex", "id": "B", "doi": "10.1000/b", "title": "Shared Title!", "year": 2025},
    ]
    result = deduplicate_records(uncertain)
    assert len(result["items"]) == 2 and len(result["possible_duplicates"]) == 1
    assert result["items"][0]["possible_duplicate_group"] == result["items"][1]["possible_duplicate_group"]

    repeated_provider_id = [
        {"provider": "OpenAlex", "id": "W42", "title": "First rendering"},
        {"provider": "openalex", "id": "w42", "title": "Updated rendering"},
    ]
    result = deduplicate_records(repeated_provider_id)
    assert len(result["items"]) == 1 and result["collapsed_exact_duplicates"] == 1
