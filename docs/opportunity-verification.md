# Opportunity verification and deadline review

ResearchBuddy treats an opportunity page as evidence to inspect, not as authority to silently rewrite research plans. Every check adds a retained `verification_history` record and updates the current summary on the opportunity.

## Evidence retained

Each check records the requested and final URL, initial and final hostname, whether the hostname changed, the bounded redirect chain, HTTP status, content type and byte length, ETag, Last-Modified value, full extracted-text hash, extracted candidate dates with their evidence snippets, confidence, classification, and review state. Failed checks retain sanitized redirect evidence and a safe error code without provider diagnostics or response bodies. History is capped at the latest 200 records per opportunity to keep storage and backups bounded.

`GET /api/v3/opportunities/{id}/verification-history` returns newest-first keyset pages as `{items, next_cursor, has_more}`. Pass `before_id=next_cursor` to continue and choose `limit` from 1 to 200.

## Source classifications

- `official`: the admitted source remains on the same site and is not expired.
- `aggregator`: the source type identifies discovery/search metadata or the request crosses to another site.
- `expired`: the stored deadline is in the past.
- `inaccessible`: URL admission, resolution, transport, HTTP, redirect, type, or size checks failed.

Content change is recorded separately as the `changed` verification status so stable source provenance does not invalidate a later unchanged review.

Classification is descriptive evidence. It does not claim that an organization, journal, or conference is trustworthy.

## Deadline safeguards

Date extraction looks for unambiguous ISO and named-month dates and retains a bounded evidence snippet for every distinct candidate. Confidence rises when deadline language is nearby, the source remains official, and the date is not in the past.

The highest-confidence candidate is stored separately in `deadline_candidate`. Verification never writes that value to `deadline`. The review state is:

- `pending`: a candidate differs from the stored deadline or no deadline is stored.
- `confirmed`: the strongest candidate matches the stored deadline.
- `needs_review`: a stored deadline is no longer present and no replacement candidate is clear.
- `accepted`: a researcher explicitly accepted the retained candidate.
- `rejected`: a researcher explicitly rejected it; the stored deadline remains unchanged.

Accepting a candidate through `POST /api/v3/opportunities/{id}/deadline-review` records a user-scoped effective deadline bound to the source hash and final URL. It updates only that researcher's derived calendar deadline and never edits a manual calendar entry. Any evidence change or verification failure makes the acceptance stale. Shared source evidence and other researchers' plans are never rewritten. The human action is added to retained verification history and is visible only to that researcher alongside public verification events.

## Network safety

The verifier admits only HTTP and HTTPS URLs with a hostname, no embedded credentials, and ports 80 or 443. Local names and private, loopback, link-local, reserved, multicast, or otherwise non-global resolved addresses are rejected. Every redirect target is checked again, redirect count is bounded, timeouts are bounded, only exact HTML/text media types are accepted, compressed documents are rejected before parsing, and response size is capped. Interactive checks are limited to researcher-owned opportunities; shared sources are refreshed only by the scheduled verifier.

These controls reduce SSRF exposure. Production egress policy should still deny access to cloud metadata and internal networks as defense in depth.
