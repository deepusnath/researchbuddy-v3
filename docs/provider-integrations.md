# Scholarly provider integration policy

ResearchBuddy treats Crossref, OpenAlex, Semantic Scholar, and ORCID responses as attributed metadata claims, not verified scholarly evidence.

## Transport policy

All adapters use `app/services/provider_http.py`:

- 15–20 second request timeouts.
- At most three attempts with bounded exponential backoff.
- Retries only for timeouts, transport failures, HTTP 429, and HTTP 5xx.
- `Retry-After` is honored up to five seconds; unbounded provider delays are not accepted in an interactive request.
- Public errors use stable codes (`rate_limited`, `timeout`, `unavailable`, `malformed_response`, `request_failed`) and do not expose upstream URLs, credentials, or transport details.
- The identifying User-Agent includes the public ResearchBuddy repository. Configured Crossref mailto and provider API keys are sent only to their respective providers.

## Bounded pagination

Crossref and OpenAlex use cursor pagination. Semantic Scholar uses offset pagination. Adapter calls are capped at 200 records even when called directly; public ResearchBuddy endpoints impose smaller limits. Pagination stops on an empty page, missing continuation token, repeated cursor, short terminal page, or the result cap.

## Cache behavior

Only successful public GET responses are cached. The cache is process-local, bounded to 256 entries, and expires Crossref/OpenAlex/Semantic Scholar results after five minutes and ORCID results after ten minutes. Failures and authenticated researcher data are never cached. Cache keys are SHA-256 hashes of provider, URL, and query parameters, so API-key query parameters are not retained in readable cache keys. A restart clears the cache.

## Metadata normalization and integrity

- Missing title, author, venue, year, citation count, URL, DOI, or type values remain `null`; adapters do not invent placeholders or convert unknown citations to zero.
- Every normalized record carries provider, provider record ID, retrieval time, claim status, and the untouched raw provider payload.
- Saving a work stores each provider payload in `literature_sources`. A canonical library row can therefore reference multiple independently attributable sources.
- Exact canonical DOI or provider-ID matches are collapsed. Existing canonical fields are not overwritten by missing fields from another provider.
- Normalized title/year matches without an exact identifier remain separate and receive a possible-duplicate group. Conflicting DOIs are explicitly flagged; uncertain records are never silently merged.
- ORCID imports are labeled `orcid_asserted` and remain researcher-asserted metadata rather than independent validation.

Provider metadata should always be checked against the original record and, where scholarly claims depend on it, the full text.
