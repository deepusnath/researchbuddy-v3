# Recommended GitHub branch protection

Protect `main` in GitHub repository settings with these rules:

- Require a pull request before merging.
- Require the following status checks:
  - `Tests and static validation`
  - `PostgreSQL integration`
  - `Dependency audit`
- Require branches to be up to date before merging.
- Require conversation resolution.
- Block force pushes and branch deletion.
- Apply the rules to administrators where practical.

The CI workflow uses read-only repository permissions, bounded job timeouts, and concurrency cancellation. Its manual `failure_probe` input intentionally fails the test job so maintainers can verify that branch protection and notifications reject a known-bad run.
