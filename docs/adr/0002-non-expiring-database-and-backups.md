# ADR-0002: Non-expiring PostgreSQL and independent encrypted backups

**Status:** Accepted
**Date:** 2026-08-11
**Deciders:** ResearchBuddy maintainer

## Context

Render's free PostgreSQL database expires after 30 days and has no backups. ResearchBuddy stores researcher accounts, projects, literature provenance, verified opportunities, graph evidence, calendars, and briefs, so an expiring datastore is unsuitable for retained production data.

## Decision

Use Neon PostgreSQL as the free-compatible persistence target. Neon's Free plan states that it has no time limit, provides 0.5 GB per project, scales idle compute to zero, and includes a limited history window plus one snapshot. This is sufficient for the current low-volume deployment, but the provider describes the Free plan as intended for development and prototyping rather than production guarantees.

Keep backups independent of the database provider. A daily GitHub Actions job creates a PostgreSQL 18 custom-format dump, restores it into an isolated PostgreSQL 18 service, compares row counts and hashes of research-integrity provenance fields, encrypts the dump with AES-256-CBC/PBKDF2, removes plaintext, and retains the encrypted artifact for 30 days.

## Rollback

Do not delete the Render database during migration. Export and verify its manifest, restore into Neon, compare the Neon manifest, update Render's `DATABASE_URL`, and run the production canary. If any check fails, restore the original Render connection string and redeploy. Retire the old database only after the rollback window has passed and a Neon backup/restore run is green.

## Consequences

- Database lifetime is no longer tied to Render's 30-day free database expiry.
- Backups remain recoverable if the primary provider is unavailable.
- GitHub must hold `PRODUCTION_DATABASE_URL` and a high-entropy `BACKUP_ENCRYPTION_KEY` in the protected `production` environment.
- Backup artifacts are encrypted before upload and expire after 30 days.
- A free provider still has quotas and no production SLA; upgrade before material or regulated research use.

## Completion evidence

- On 2026-08-11, the Render source and Neon target both reported schema version 2, identical row counts, and integrity digest `3facc8e412b6e7fe71494c5acd23ae6cde267695a145e4f179316abbed21faf9` before cutover.
- Render deployed commit `fe5f8cd` with Neon as `DATABASE_URL`; the live health check reported PostgreSQL and schema version 2.
- GitHub Actions run `31449433401` created the first production dump, restored it into isolated PostgreSQL 18, matched the live provenance manifest, encrypted the dump, removed plaintext, and uploaded the 30-day artifact.
- The old Render database remains unchanged during the rollback window.
- New post-cutover account, project, session, and audit rows make later manifests intentionally differ from the frozen migration baseline. Restore verification compares each backup against a manifest captured in the same backup run.

## Sources checked

- Neon pricing and plan limits: https://neon.com/pricing (checked 2026-08-11)
- Render free database limitations: https://render.com/docs/free (checked 2026-08-11)
