# ADR-0001: PostgreSQL for deployed persistence

**Status:** Accepted
**Date:** 2026-08-11
**Deciders:** ResearchBuddy maintainer

## Context

ResearchBuddy V3 stores accounts, projects, literature, opportunities, verification history, calendars, and briefs in SQLite. SQLite is appropriate locally, but Render's free web-service filesystem is ephemeral. A restart, redeploy, or idle spin-down can erase deployed data. V3.1 must retain the zero-configuration local workflow while supporting durable hosted storage.

## Decision

Support both SQLite and PostgreSQL behind a small DB-API compatibility layer. Keep parameterized application queries in one place, translate SQLite `?` placeholders for PostgreSQL, and use PostgreSQL `RETURNING id` to preserve existing insert behavior. Schema initialization is tracked in a `schema_migrations` table and remains idempotent.

Production receives `DATABASE_URL` from the hosting provider. Local development continues to default to SQLite.

## Options Considered

### SQLite on a paid persistent disk

| Dimension | Assessment |
|---|---|
| Complexity | Low |
| Cost | Requires paid compute and disk |
| Scalability | Single-instance writes |
| Portability | Tied to a mounted filesystem |

### PostgreSQL with a compatibility layer

| Dimension | Assessment |
|---|---|
| Complexity | Medium |
| Cost | Free preview tiers exist; production can upgrade independently |
| Scalability | Supports multiple application instances |
| Portability | Standard managed database interface |

### Full ORM rewrite

| Dimension | Assessment |
|---|---|
| Complexity | High |
| Cost | Significant regression risk for the current compact codebase |
| Scalability | Good |
| Portability | Good, but unnecessary for V3.1 |

## Consequences

- Hosted data no longer depends on the web service's filesystem.
- Local setup remains simple.
- Database-specific SQL must pass compatibility tests.
- A future ORM remains possible but is not required for durable deployment.
- Free hosted database retention limits still apply; production requires a non-expiring database plan and backups.

## Action Items

1. Add PostgreSQL driver and connection adapter.
2. Add versioned schema initialization and tests.
3. Connect the Render Blueprint service to PostgreSQL.
4. Add secure maintenance endpoints and external scheduling.
5. Verify deployment and persistence across a redeploy.
