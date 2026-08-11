from __future__ import annotations

import asyncio
import copy
import json
import time
from dataclasses import dataclass
from hashlib import sha256
from typing import Any

import httpx


@dataclass(frozen=True)
class ProviderPolicy:
    timeout_seconds: float = 15
    attempts: int = 3
    backoff_seconds: float = 0.4
    cache_ttl_seconds: int = 300


POLICIES = {
    "Crossref": ProviderPolicy(),
    "OpenAlex": ProviderPolicy(),
    "Semantic Scholar": ProviderPolicy(timeout_seconds=20),
    "ORCID": ProviderPolicy(timeout_seconds=20, cache_ttl_seconds=600),
}


class ProviderError(RuntimeError):
    def __init__(self, provider: str, code: str, message: str, *, status_code: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.provider = provider
        self.code = code
        self.status_code = status_code
        self.retryable = retryable

    def public_message(self) -> str:
        if self.code == "rate_limited":
            return f"{self.provider} rate limit reached; retry later"
        if self.code in {"timeout", "unavailable"}:
            return f"{self.provider} is temporarily unavailable"
        if self.code == "malformed_response":
            return f"{self.provider} returned an invalid response"
        return f"{self.provider} request failed"

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "code": self.code,
            "message": self.public_message(),
            "status_code": self.status_code,
            "retryable": self.retryable,
        }


_CACHE: dict[str, tuple[float, Any]] = {}
_CACHE_LIMIT = 256


def clear_provider_cache() -> None:
    _CACHE.clear()


def _cache_key(provider: str, url: str, params: dict[str, Any] | None) -> str:
    payload = json.dumps([provider, url, sorted((params or {}).items())], sort_keys=True, default=str)
    return sha256(payload.encode()).hexdigest()


def _cached(key: str) -> Any | None:
    cached = _CACHE.get(key)
    if not cached:
        return None
    expires_at, value = cached
    if expires_at <= time.monotonic():
        _CACHE.pop(key, None)
        return None
    return copy.deepcopy(value)


def _store(key: str, value: Any, ttl: int) -> None:
    if ttl <= 0:
        return
    now = time.monotonic()
    for existing, (expires_at, _) in list(_CACHE.items()):
        if expires_at <= now:
            _CACHE.pop(existing, None)
    while len(_CACHE) >= _CACHE_LIMIT:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = (now + ttl, copy.deepcopy(value))


def malformed(provider: str, detail: str = "Unexpected response shape") -> ProviderError:
    return ProviderError(provider, "malformed_response", detail)


async def get_json(
    provider: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    client: httpx.AsyncClient | None = None,
    policy: ProviderPolicy | None = None,
) -> Any:
    selected = policy or POLICIES.get(provider, ProviderPolicy())
    key = _cache_key(provider, url, params)
    cached = _cached(key)
    if cached is not None:
        return cached

    owns_client = client is None
    active_client = client or httpx.AsyncClient(
        timeout=httpx.Timeout(selected.timeout_seconds),
        headers=headers,
        follow_redirects=True,
    )
    try:
        for attempt in range(selected.attempts):
            response = None
            try:
                response = await active_client.get(url, params=params, headers=None if owns_client else headers)
            except httpx.TimeoutException as exc:
                error = ProviderError(provider, "timeout", str(exc), retryable=True)
            except httpx.TransportError as exc:
                error = ProviderError(provider, "unavailable", str(exc), retryable=True)
            else:
                if response.status_code == 429:
                    error = ProviderError(provider, "rate_limited", "HTTP 429", status_code=429, retryable=True)
                elif 500 <= response.status_code <= 599:
                    error = ProviderError(provider, "unavailable", f"HTTP {response.status_code}", status_code=response.status_code, retryable=True)
                elif response.is_error:
                    raise ProviderError(provider, "request_failed", f"HTTP {response.status_code}", status_code=response.status_code)
                else:
                    try:
                        payload = response.json()
                    except (ValueError, json.JSONDecodeError) as exc:
                        raise malformed(provider, str(exc)) from exc
                    _store(key, payload, selected.cache_ttl_seconds)
                    return payload

            if attempt + 1 >= selected.attempts:
                raise error
            retry_after = 0.0
            if response is not None and response.status_code == 429:
                try:
                    retry_after = min(float(response.headers.get("retry-after", "0")), 5.0)
                except ValueError:
                    retry_after = 0.0
            await asyncio.sleep(max(retry_after, selected.backoff_seconds * (2**attempt)))
    finally:
        if owns_client:
            await active_client.aclose()

    raise ProviderError(provider, "unavailable", "Request attempts exhausted", retryable=True)
