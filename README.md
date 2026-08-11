# ResearchBuddy OS V3

A runnable V3 of the AI-native Research Operating System.

V3 is an additive upgrade: existing V2 accounts, projects, opportunities, shortlists, and alerts remain usable. SQLite migrations use `CREATE TABLE IF NOT EXISTS` and run at application startup.

## V3 capabilities

- **Researcher Intelligence Agent** — grounded portfolio readiness, literature coverage, venue signals, and next-action gaps
- **Research Knowledge Graph** — rebuildable project/work/topic/theory/method/venue nodes with provenance-bearing edges
- **Literature Library** — persistent records, project linking, tags, notes, evidence status, provider payload, and idempotent imports
- **Scholarly providers** — normalized Crossref, OpenAlex, and Semantic Scholar search with per-provider failure isolation
- **ORCID import** — public ORCID profile/work import with identifier validation and explicit attribution
- **Conference Radar** and **Journal & Special Issue Radar** — separate views over verified-source opportunities, plus descriptive Crossref publication signals
- **Persistent opportunity verification** — every successful, changed, or failed check is retained in `verification_history`
- **Research calendar** — manual milestones plus idempotent shortlist-deadline synchronization
- **Research portfolio strategist** — workflow-readiness heuristics and evidence-aware action recommendations
- **Daily/weekly researcher briefs** — persisted, reproducible snapshots of upcoming work, unread alerts, and portfolio priorities

The V3 API is under `/api/v3`; V2 routes remain available for compatibility.

## V3.3 opportunity evidence and deadline review

- Verification records requested and final URLs, redirect/domain changes, status and content metadata, retained date evidence, and extraction confidence.
- Sources are classified as official, aggregator, expired, or inaccessible; content change is tracked separately as verification status.
- Candidate deadlines never replace a stored deadline automatically. A researcher must explicitly accept or reject the retained candidate in Opportunity Radar.
- HTTP(S)-only URL admission, public-address resolution, per-redirect validation, bounded redirects, and response limits protect the verifier from unsafe targets.
- Schema migration 4 adds bounded verification history and human-review fields.

## V3.2 provider integrity and provenance

- Crossref, OpenAlex, Semantic Scholar, and ORCID share bounded retry, timeout, cache, and normalized-error behavior.
- Cursor/offset pagination is capped to prevent unbounded provider requests.
- Missing bibliographic fields remain unknown rather than being invented or converted to zero.
- Exact DOI and provider-ID matches deduplicate while retaining every raw provider source.
- Uncertain normalized title/year matches stay separate and are explicitly flagged for review.
- Schema migration 3 adds independently attributable `literature_sources` records.

## V3.1 reliability and security

- SQLite remains the zero-configuration local default; deployed environments can use PostgreSQL through the same parameterized query layer.
- Database initialization is versioned in `schema_migrations`; migration 2 adds persistent login-attempt throttling.
- Sessions can be revoked through `/api/auth/logout`.
- Responses include content-type, framing, referrer, permissions, and HTTPS transport security headers.
- Scheduled maintenance uses short-lived GitHub Actions OIDC credentials restricted to this repository, its `main` branch, and the maintenance workflow. No permanent scheduler secret is required.
- The architecture decision and trade-offs are recorded in `docs/adr/0001-production-persistence.md`.

## Free deployment

This repository includes a Render Blueprint in `render.yaml`. Connect the GitHub repository in Render and create a Blueprint deployment; commits to the default branch then deploy automatically. `DATABASE_URL` is a dashboard-managed secret so Blueprint syncs cannot replace the selected production provider.

The live deployment uses a non-expiring Neon Free PostgreSQL project in Singapore. A daily workflow creates an encrypted dump, restores it into isolated PostgreSQL 18, verifies research-provenance integrity, and retains the encrypted artifact for 30 days. Free web and database services still have quotas, cold starts, and no production SLA; upgrade before material or regulated research use.

## Existing V2 foundations retained

- Local account registration and login
- Persistent SQLite database, using Python's built-in SQLite support
- Research profile and project CRUD
- Official CFP / special-issue watchlist
- Manual addition of official opportunity URLs
- Scheduled source re-verification with change detection using a lightweight built-in background thread
- Deadline notifications for shortlisted opportunities
- Project-to-opportunity fit scoring with explanations
- Shortlisting tied to a specific project
- Integrity-safe abstract scaffolding that never invents missing results
- Backward submission planning from stored deadlines
- Live Crossref scholarly search and journal radar without an API key
- Optional OpenAlex and Semantic Scholar adapters
- Optional Brave Search CFP discovery, stored as **unverified candidates** until checked
- Agent run history and alerts
- Static web UI served from the FastAPI app

## Run locally

```bash
cd researchbuddy-v2
python3 -m venv .venv
source .venv/bin/activate       # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000`. API docs are at `http://127.0.0.1:8000/docs`.

Create an account, then click **Load demo portfolio** to load the initial SDT/gamification research workspace.

## Provider configuration

Crossref works without authentication. Set `CROSSREF_MAILTO` for polite identification. Set `OPENALEX_API_KEY` for OpenAlex, and optionally `SEMANTIC_SCHOLAR_API_KEY` for Semantic Scholar. For live web CFP discovery, set `BRAVE_SEARCH_API_KEY`.

Discovered pages are deliberately stored as **unverified candidates**. ResearchBuddy does not treat a search result as an official call until it is checked.

## Scheduled agent

Every `VERIFY_INTERVAL_HOURS`, ResearchBuddy safely fetches stored opportunity source pages, hashes page text to detect changes, records a retained verification event, alerts users if shortlisted CFP sources change, synchronizes already-stored deadlines, and creates deadline reminders. Extracted candidate deadlines remain pending until explicit human review. The same cycle persists daily briefs and weekly briefs on Mondays.

For production, move scheduled work to a dedicated queue/worker so multiple API workers cannot duplicate jobs.

## Research integrity

The Abstract Agent distinguishes conceptual work, proposed empirical studies, collected-but-unanalyzed data, and verified results. Missing findings are not inferred. The deterministic abstract scaffold always works without an LLM key.

Imported ORCID and scholarly-provider records are labeled as metadata claims, not independently verified evidence. Portfolio readiness is explicitly a workflow heuristic—not a quality score, acceptance forecast, or bibliometric evaluation. Discovered opportunity pages remain unverified until checked, and synchronized calendar deadlines retain an official-source verification warning.

## Tests

```bash
pytest -q
```

GitHub Actions also runs Python compilation, JavaScript and deployment-YAML validation, the complete SQLite test suite, a real PostgreSQL integration flow, and dependency vulnerability auditing. See `docs/branch-protection.md` for the required `main` branch gates.

Production database migration, encrypted backup, restore verification, and rollback procedures are documented in `docs/database-runbook.md`.

Scholarly-provider retry, pagination, caching, normalization, provenance, and deduplication rules are documented in `docs/provider-integrations.md`.

Opportunity source evidence, deadline extraction, review states, and SSRF safeguards are documented in `docs/opportunity-verification.md`.
