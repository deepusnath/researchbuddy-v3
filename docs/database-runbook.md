# Production database runbook

## Required configuration

1. Create a Neon project in the Singapore region when available, using PostgreSQL 18.
2. In Render, set `DATABASE_URL` to Neon's pooled connection string and keep it secret.
3. Create a protected GitHub environment named `production` with:
   - `PRODUCTION_DATABASE_URL`: the direct Neon connection string used by `pg_dump`.
   - `BACKUP_ENCRYPTION_KEY`: at least 32 random bytes, stored separately in the maintainer's password manager.
4. Run **Production database backup** manually and retain its green run URL as migration evidence.

Never put database URLs, passwords, decrypted dumps, or backup keys in issues, commits, logs, or repository files.

## Migration

1. Put the application in a short maintenance window, stop user writes, and retain the original Render `DATABASE_URL` for rollback.
2. Capture a source manifest with `python -m scripts.database_integrity snapshot`.
3. Run `pg_dump --format=custom --no-owner --no-privileges` against Render using PostgreSQL 18 client tools.
4. Restore into an empty Neon database with `pg_restore --no-owner --no-privileges`.
5. Before allowing writes, capture the Neon manifest and compare schema version, every table's row count, and the integrity digest. After cutover, new writes will correctly change the manifest.
6. Change Render's `DATABASE_URL`, redeploy, and verify `/api/health` reports `database: postgresql`.
7. Exercise login, library provenance, opportunity verification history, knowledge graph, and calendar reads.
8. Trigger the encrypted backup workflow and confirm its isolated restore verification passes.

## Rollback

Restore Render's prior `DATABASE_URL` and redeploy. Do not write to both databases. If Neon accepted writes before rollback, export those rows and reconcile them explicitly before attempting migration again.

## Restore from an encrypted artifact

1. Download the selected `researchbuddy-backup-<run-id>` artifact from a successful workflow run.
2. Verify `sha256sum -c researchbuddy.dump.enc.sha256`.
3. Decrypt locally with the separately stored key:
   `openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -md sha256 -pass env:BACKUP_ENCRYPTION_KEY -in researchbuddy.dump.enc -out researchbuddy.dump`
4. Restore only into a new isolated database and run the integrity manifest comparison before changing production.
5. Securely remove the plaintext dump after verification.

## Monitoring and expiry checks

- GitHub records a failed scheduled run if the production database is unreachable, secrets are missing, the dump fails, restore fails, provenance changes, encryption fails, or upload fails.
- Review the **Production database backup** workflow at least weekly and before every release.
- Treat the absence of a successful run within 26 hours as an incident.
- Review Neon storage and compute usage monthly. The selected plan has no time expiry, but quota exhaustion can still interrupt service.
- `/api/health` performs a live database query; Render should only consider the service healthy when that query succeeds.
