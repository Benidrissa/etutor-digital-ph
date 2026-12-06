---
title: "[prod-smoke] Production tenant smoke is RED"
labels: ["bug", "priority:high", "observability", "automated"]
assignees: []
---

The hourly production read-only smoke ([`./.github/workflows/prod-smoke.yml`](../../.github/workflows/prod-smoke.yml)) failed at least once. While this issue is open, subsequent failures append a comment instead of spamming new issues.

**Latest failing run**: {{ env.RUN_URL }}

**What the smoke checks**: see [`frontend/e2e/smoke/critical-paths.spec.ts`](../../frontend/e2e/smoke/critical-paths.spec.ts). For each production tenant (list kept in the `PROD_SMOKE_TENANTS` secret), anonymous and read-only:
- `/api/v1/courses` returns 200 and a JSON array (needs the database)
- public settings endpoint returns `settings` and `branding`
- `/api/v1/health/ready` reports `ready` (database and Redis; skipped while a tenant does not have it yet)
- protected user/admin endpoints reject anonymous with 401 (auth-bypass sentinels)
- the `/fr/login` form renders

**What to do**:

1. Open the workflow run linked above. Tenant URLs are masked on purpose (public repo): the log names the tenant **label** and the failing check.
2. Match the label to the `PROD_SMOKE_TENANTS` secret entry to find the tenant.
3. Triage: if every tenant fails on the DB-backed check, suspect the shared Postgres/Redis first. If an empty tenant list is reported, the secret is missing.
4. Real regression: file a fix issue, link it here, and **leave this open** until the smoke is green again. Transient (network, runner flake): close with a `transient` label.
5. The smoke does not auto-close this issue (intentional paper trail). Close manually after triage.

Full runbook: [DEPLOY.md > Monitoring](../../DEPLOY.md#monitoring) and [DEPLOY.md > Smoke is RED](../../DEPLOY.md#smoke-is-red-what-now).
