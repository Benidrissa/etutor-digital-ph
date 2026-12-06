# Deploy runbook

Operational reference for staging + production. Closes #2122 (supersedes the older #1744).

This document covers **how Sira gets built, where it runs, and what to do when things break**. Read this whole file before your first prod deploy. Emergency-mode skim: jump straight to ["Smoke is RED, what now?"](#smoke-is-red-what-now).

---

## TL;DR

- **Staging** auto-deploys on every `push` to `main`. URL: `https://etutor.elearning.portfolio2.kimbetien.com` (FE) + `https://api.elearning.portfolio2.kimbetien.com` (BE). Server: `deploy@167.86.115.58`.
- **Production** is a set of per-tenant instances (one domain per tenant) on `deploy@94.250.201.110`, provisioned and updated from the reseller console (Tenants -> Update / Update all tenants). **No workflow in this repo deploys production** (the `deploy-production` job was removed in #2811). `app.sira-donnia.org` / `api.sira-donnia.org` (the old single-tenant app) are retired.
- **Build pipeline**: GH Actions → `ghcr.io/benidrissa/etutor-digital-ph/{backend,frontend,mms-tts,nllb}` → server pulls changed layers (replaces SCP since 2026-04-05).
- **Hourly prod smoke** runs from `.github/workflows/prod-smoke.yml` (#2118). On failure it auto-opens / comments a tracking issue.
- **Persona E2E suite** runs in PR CI (#2117); `e2e` job in `.github/workflows/ci.yml` against staging.

---

## Topology

### Staging

| Component | Where | Deployed via |
|---|---|---|
| FE | `etutor.elearning.portfolio2.kimbetien.com` | GH Actions → ghcr.io image, pulled by `docker compose` on `167.86.115.58` |
| BE | `api.elearning.portfolio2.kimbetien.com` | Same |
| Postgres / Redis / MinIO / mms-tts / nllb | Same Docker Compose stack on `167.86.115.58:/home/deploy/etutor/` | Static images, rebuilt only on infra changes |

Trigger: any `push` to `main` runs `.github/workflows/deploy.yml` (staging only). A bare `workflow_dispatch` re-runs the same staging deploy by hand.

### Production

Production is **not one app**: it is a set of tenants, each with its own domain, backend, frontend and database (inside the shared Postgres), managed from the reseller console (separate repo).

| Component | Where | Deployed via |
|---|---|---|
| Tenant FE + BE | One compose project per tenant (`tenant-<slug>`) on `94.250.201.110`. Traefik routes `Host(<domain>) && PathPrefix(/api)` and `Host(api.<domain>)` to the tenant backend, everything else to the tenant frontend | Reseller console: Tenants -> Update (see [How to deploy](#production-tenants-from-the-console)) |
| Shared infra (postgres/redis/minio for *all* tenants + console) | `/home/deploy/etutor/` on `94.250.201.110` (container names `etutor-postgres`, `etutor-redis`, `etutor-minio`) — see memory `prod_etutor_shared_infra` | Compose file `docker-compose.prod.sira-donnia.yml`, by hand only. Prefer `docker update --restart unless-stopped etutor-postgres etutor-redis` on the live containers; applying the file (`docker compose up -d postgres redis minio`, never a bare `up -d`: it would start the stopped legacy app) recreates changed services, a short outage for every tenant. **Never stop the shared trio**. `postgres` and `redis` now have `restart: unless-stopped` (#2811): without it they stayed down after the 2026-10-18 host restart until 2026-12-03 |
| Old single-tenant app (backend/frontend/celery-worker/mms-tts/nllb) | Same `~/etutor` project | **Retired and deliberately stopped.** Do not start it; no workflow deploys it any more |

Bare `sira-donnia.org` is a **parked domain** (root -> `/lander` -> search-network redirect). Never use it as a target. Staging path uses a different domain entirely.

---

## How to deploy

### Staging (automatic)

```bash
git push origin main      # triggers .github/workflows/deploy.yml on main
```

CI runs: lint + test + build → push images to ghcr.io → SSH to staging → `docker compose pull && docker compose up -d`. Watch the run: `gh run watch` (per memory `feedback_deploy_speed.md`: don't block on it; check status once and move on).

### Production (tenants, from the console)

Production is updated from the reseller console, not from this repo: open **Tenants** and use **Update** (one tenant) or **Update all tenants**. Behind the buttons (`update_tenant_endpoint` / `update_all_tenants_endpoint` in the console backend, `app/services/tenant_update.py`), for each tenant in turn:

1. Regenerate the tenant's `docker-compose` file from the console's current template (picks up Traefik routing rules, image tags, ...).
2. `docker compose pull` the new backend/frontend images (`:latest`).
3. Heal known `alembic_version` drift inherited from the provisioning baseline, and apply idempotent column patches.
4. Test `alembic upgrade head` against the tenant DB in a throwaway container of the new image. If it fails, the tenant keeps running on its old image (status `rollback`) and the other tenants are still processed.
5. On success, recreate the tenant's containers (`docker compose up`) on the new image, then re-read and store the tenant's version.

Rules (memory `feedback_never_prod_without_green_staging.md`): update production only when:
1. The change has been on staging for at least one validated test cycle,
2. An authenticated smoke against staging has passed (the persona suite at minimum),
3. The owner explicitly gave the go-ahead ("prod" typed; `deploy` alone always means staging).

`make prod-deploy` no longer dispatches anything: it prints these instructions and exits non-zero. Do not recreate the old production deploy job; it would restart the stopped single-tenant app next to the shared database.

### What CI does NOT do (yet)

- **No SHA pinning** — images use `:latest` tag. A subsequent deploy can silently move `:latest`. **#2119 will fix this** by digest-pinning.
- **No pre-deploy DB backup** — if a migration drops a column wrongly, restoring is a manual restore-from-yesterday's pgdump. **#2119 will add a pre-deploy snapshot.**
- **No post-deploy smoke gate** — once images deploy, CI considers the job done. The hourly prod smoke (#2118) catches breakage but with up to 60-minute latency. **#2119 will add a post-deploy synchronous smoke that gates the deploy.**

Until #2119 lands, the operator is the safety net: watch the prod-smoke channel after every deploy.

---

## Rollback

Today (pre-#2119): manual.

```bash
ssh deploy@94.250.201.110
cd /home/deploy/etutor
# Identify the previous good image digest from your local notes / Slack:
# the deploy.yml workflow log lists `docker pull ghcr.io/.../backend@sha256:...`
docker compose pull backend:<previous-tag>     # if you know the tag
docker compose up -d backend
# Or the nuclear option: pull a specific known-good ghcr.io tag for ALL services
# and recreate the whole compose stack.
```

After #2119 lands: `make prod-rollback` will fetch the previously-pinned digest from a recorded artifact and redeploy that.

### Rolling back below a migration

Migrations run only from `deploy.yml` (`alembic upgrade head`): swapping the image never runs a downgrade, and no container migrates at start-up. When the image you roll back to has an older Alembic head than the database, run the downgrade **with the current image, before the swap**:

```bash
docker compose exec -T -e PYTHONPATH=/app backend uv run alembic current
docker compose exec -T -e PYTHONPATH=/app backend uv run alembic downgrade <older image's head>
# then pull and start the older image as above
```

**Module stories (`107_story_module_binding`).** Before running any image whose Alembic head is older than `107_story_module_binding` (the per-lesson story release is at `106_add_story_unit_binding`; go further down if the older image needs it), run at least:

```bash
docker compose exec -T -e PYTHONPATH=/app backend uv run alembic downgrade 106_add_story_unit_binding
```

The downgrade deletes the module story rows (`module_id IS NOT NULL AND module_unit_id IS NULL`). Older code takes such a row for a hand-authored week: it would list every module story to every learner and serve it, paid units and quiz answers included, with `Cache-Control: public, max-age=3600`, bypassing the subscription gate and the story-mode switch. If the downgrade cannot run, delete those rows by hand before the older image starts:

```bash
docker compose exec -T postgres psql -U postgres santepublique_aof -c \
  "DELETE FROM story_courses WHERE module_id IS NOT NULL AND module_unit_id IS NULL"
```

The lesson chapter rows stay. After the next forward deploy, module stories are merged again on demand from the cached chapters.

---

## Backup + restore

Implemented in [`infrastructure/backup/`](infrastructure/backup/README.md) (#2513). Full install, rclone and restore instructions are in its README.

- **Schedule** (deploy user crontab on the production host): `pg-backup.sh` nightly at 01:30 UTC, `media-sync.sh` weekly, `pg-restore-drill.sh --from-remote` monthly.
- **What**: every database on the shared `etutor-postgres` (tenant DBs, console DB), listed at run time, plus roles (`globals.sql`) and a `MANIFEST` (sizes, sha256, alembic revisions).
- **Local**: `/home/deploy/backups/pg/<UTC stamp>/`, 7 days, always at least the newest 2 runs. Aborts before writing if less than 5 GB is free.
- **Off-host**: gpg-AES256 encrypted archive uploaded with rclone to `BACKUP_REMOTE` (35 days). The destination is an owner decision and is **not configured yet**: until then backups are local-only. Keep the passphrase in the owner's password manager, without it the off-host copies are unreadable. MinIO buckets go to an rclone crypt remote.
- **Drill**: `make prod-restore-drill` (newest local run) or `pg-restore-drill.sh --from-remote` on the host. It restores into a throwaway container with no network and prints PASS/FAIL.
- **Ad hoc backup**: `make prod-backup`.
- **Never** `pg_restore` over a live database: restore to a new name, verify, swap during a maintenance window with that tenant's backend and celery stopped.

Note: the pre-deploy dump of the old `deploy-production` workflow job (retired in #2811) only ever covered the legacy `santepublique_aof` database, never the tenant databases.

---

## Monitoring

Production is a set of per-tenant instances (one domain each) plus the shared postgres/redis/minio in the `~/etutor` compose project and the console. Three independent layers watch it.

### 1. Hourly tenant smoke (GitHub Actions)

`.github/workflows/prod-smoke.yml` runs `frontend/e2e/smoke/critical-paths.spec.ts` against every tenant listed in the `PROD_SMOKE_TENANTS` repository secret. The repo is public, so tenant domains live only in that secret; the workflow masks them and logs show tenant **labels**, never URLs.

Format: one `label=https://base.url` entry per line (commas also work). Labels are short slugs (letters, digits, `-`, `_`); only `https://` URLs are accepted. Labels **are** printed in the public logs: use neutral ones (`t1`, `t2`, ...) if tenant names should not be public.

```bash
gh secret set PROD_SMOKE_TENANTS --repo Benidrissa/etutor-digital-ph <<'LIST'
acme=https://learn.example.org
school2=https://elearning.example.com
LIST
```

An ad-hoc run (`workflow_dispatch`) can override the list with its `tenants` input, same format. Workflow inputs are not secret and are visible in this public repo, so use that input only for fake or test hosts (for example a deliberately broken entry to check the smoke goes red); use the secret for real runs. An empty or missing secret makes the job fail loudly.

### 2. External uptime monitor (OWNER ACTION)

The Actions smoke depends on GitHub (Actions can be blocked, for example by a billing lock). Set up an HTTP-check service that is independent of GitHub and of both hosts, and that alerts by **email and SMS**:

- one monitor per tenant on `https://<tenant-domain>/api/v1/health/ready` (expect HTTP 200). Until a tenant runs an image containing this endpoint, use `https://<tenant-domain>/api/v1/courses` instead;
- one monitor on the console: `https://console.sira-donnia.org`;
- interval 5 minutes.

`/api/v1/health/ready` checks Postgres and Redis (3 s bound each) and answers 503 if either fails. `/health` stays dependency-free on purpose (Traefik and deploy healthchecks use it), so never monitor on it alone.

### 3. GitHub failure emails

Enable Settings -> Notifications -> Actions (failed workflows) so failed runs also reach your inbox. The scheduled smoke also opens or updates a `[prod-smoke]` tracking issue.

---

## Smoke is RED, what now?

The hourly cron (`.github/workflows/prod-smoke.yml`) opens or comments on a tracking issue titled `[prod-smoke] Production tenant smoke is RED`. There is no report artifact (public repo, it would expose tenant URLs): triage from the **job log**, which names the tenant label and the failing check. Map a label to a tenant through the `PROD_SMOKE_TENANTS` secret (see Monitoring).

**Reading the failure**:

| Failing check | Likely cause |
|---|---|
| `PROD_SMOKE_TENANTS is empty` | secret missing or blank; set it (see Monitoring) |
| every tenant: courses list or readiness | shared postgres/redis down (see below) |
| one tenant: everything, DNS or connection error | that tenant's stack or Traefik route is down |
| one tenant: courses 5xx, others fine | that tenant's backend or its schema |
| users/me or admin not 401 | **auth-bypass regression: treat as a security incident** |
| login page only | tenant frontend container down or broken build |

**Triage order** (5-minute time budget; escalate if exceeded):

1. **Open the workflow run** linked from the tracking issue.
2. **Shared services first** (without a restart policy they once stayed down for 6 weeks):
   ```bash
   ssh deploy@94.250.201.110
   docker ps -a --filter name=etutor-postgres --filter name=etutor-redis --filter name=etutor-minio
   docker start etutor-postgres etutor-redis   # only if Exited; never stop or recreate them casually
   ```
3. **Check Traefik logs**: `docker logs etutor-traefik --tail 200`. 404 storms = a service container down; connection refused = a backend container down.
4. **Check the tenant's containers** (`docker ps` filtered by the tenant name) and their logs.
5. **Check Sentry** (`https://sentry.io/organizations/sira/projects/sira-prod/`) for a 5xx spike.
6. **If a recent deploy is the suspect**: rollback (see above). Restore service first, dig later.

Categories:
- **Real prod regression**: file a fix issue, link it to the tracking issue, **leave the tracking issue open** until the smoke is green for 24h.
- **Transient (network blip, runner flake)**: close with a `transient` label.
- **Readiness skipped (404)**: the tenant does not run an image with `/api/v1/health/ready` yet; not a failure.

---

## Makefile prod-* targets

Thin wrappers around `gh workflow run` + SSH (except `prod-deploy`, which is retired). Run from the repo root.

```bash
make prod-deploy           # retired (#2811): prints how to update tenants from the console, exits non-zero
make prod-status           # SSH to prod, docker compose ps + recent logs
make prod-rollback         # (pending #2119) — restore previous-pinned image digest
make prod-backup           # run the installed pg-backup.sh on prod (see Backup + restore)
make prod-restore-drill    # run the installed pg-restore-drill.sh on prod
make prod-smoke            # gh workflow run prod-smoke.yml --ref main (manual smoke)
```

`prod-rollback` prints a `# TODO(#2119)` notice today; #2119 fills it in.

---

## Required GitHub Actions secrets

These must be set on the repo for CI + deploy to work. Verify with `gh secret list`.

| Secret | Used by | Purpose |
|---|---|---|
| `GHCR_TOKEN` | `deploy.yml` | Push images to `ghcr.io` |
| `DEPLOY_KEY_STAGING` | `deploy.yml` | SSH key to `deploy@167.86.115.58` |
| `E2E_LEARNER_PASSWORD` | `ci.yml` (#2117) | Persona suite — staging fixture (set 2026-05-01) |
| `E2E_ORG_OWNER_PASSWORD` | `ci.yml` (#2117) | Same |
| `E2E_SUB_ADMIN_PASSWORD` | `ci.yml` (#2117) | Same |
| `E2E_ADMIN_PASSWORD` | `ci.yml` (#2117) | Same |

**No longer used by `deploy.yml` (#2811):** the `deploy-production` job was deleted, so these repo secrets were only read by it and are safe to delete once this change is merged to main (they are listed by name only): `PROD_POSTGRES_PASSWORD`, `PROD_ANTHROPIC_API_KEY`, `PROD_MOONSHOT_API_KEY`, `PROD_OPENAI_API_KEY`, `PROD_GOOGLE_API_KEY`, `PROD_ENCRYPTION_KEY`, `PROD_SENTRY_DSN`, `PROD_NEXT_PUBLIC_SENTRY_DSN`, `PROD_NEXT_PUBLIC_POSTHOG_KEY`, `PROD_NEXT_PUBLIC_POSTHOG_HOST`, `PROD_SMS_RELAY_API_KEY`, `PROD_SMS_RELAY_TRUSTED_SENDERS`, `PROD_MINIO_ACCESS_KEY`, `PROD_MINIO_SECRET_KEY`, `PROD_HEYGEN_API_KEY`, and `PROD_DEPLOY_SSH_KEY` (`generate-lesson-story.yml` is staging-only since #2811). Deleting `PROD_DEPLOY_SSH_KEY` here does not revoke it: also remove its public key from `~/.ssh/authorized_keys` of the `deploy` user on the production host.

Tokens for paid APIs (Anthropic, OpenAI, HeyGen) are managed *on the server's `.env`*, not as GH Actions secrets — CI never touches them.

---

## Common operations

### Tail prod backend logs
```bash
ssh deploy@94.250.201.110 'cd /home/deploy/etutor && docker compose logs -f --tail=100 backend'
```

### Restart a stuck container
```bash
ssh deploy@94.250.201.110 'cd /home/deploy/etutor && docker compose restart celery-worker'
```

### Run an Alembic migration manually on prod
```bash
ssh deploy@94.250.201.110 'cd /home/deploy/etutor && docker compose exec backend uv run alembic upgrade head'
```
Per memory `feedback_never_prod_without_green_staging`: don't do this without staging-validation first.

### One-off Python in the backend container
```bash
ssh deploy@94.250.201.110 \
  'cd /home/deploy/etutor && docker compose exec backend /app/.venv/bin/python -c "..."'
```

---

## Story mode: bundled prop library and shared stock art (#2714)

- **Prop library: nothing to run.** The backend image carries the CC0 sticker pack (`backend/app/data/story_library`). The API imports it in the background at start (after `alembic upgrade head`, because the deploy recreates the backend), on staging, production and every tenant, whatever the provisioning repository does. It is versioned (`library_version` and the file's sha256), idempotent, and logs instead of failing. Check: `docker logs etutor-backend 2>&1 | grep story_library_seed`, and `SELECT count(*) FROM story_library_assets;`. Turn off with `STORY_LIBRARY_AUTOSEED=false`.
- **Shared stock art: one reviewed step per stack.** Existing art is never replaced. To seed the stock from a course whose art you like (no AI call), inside the backend container: `python scripts/promote_story_stock.py promote --course <slug>` (dry run), then with `--apply`; `list` to review each image; `approve <id> ... --apply` (or `--all-candidates`) once a human checked it. New courses of the stack then adopt approved stock instead of drawing.
- A change to the pack is a new `library_version` in `backend/app/data/story_library/library.json` and `infrastructure/asset-foundry/library/manifest.json`; the next deploy re-imports it.

## Memory references

The following memory entries are load-bearing for prod operations — read them before deviating from the patterns above:

- `production_server.md` — IP, domains, Traefik routing
- `deployment_server.md` — staging server details
- `server_architecture.md` — CI/CD pipeline shape
- `prod_etutor_shared_infra.md` — never stop the shared infra trio
- `feedback_never_prod_without_green_staging.md` — prod-deploy gate
- `feedback_paid_external_apis.md` — don't burn HeyGen/Anthropic/OpenAI on validation re-runs
- `feedback_no_main_branch.md` — never `git checkout main`; let automation handle main
- `feedback_no_manual_merge.md` — never `gh pr merge` from CLI
- `repo_merge_methods.md` — main requires `--squash`, dev uses `--merge`

---

## What's next (out of scope for this PR)

- **#2119** — deploy hardening (SHA pinning, pre-deploy backup, post-deploy smoke gate, auto-rollback). Will fill in the `# TODO(#2119)` placeholders in this doc + Makefile.
- **#2120** — observability audit (Sentry/PostHog instrumentation gaps). Will add explicit alert thresholds to this doc.
- **#2121** — Lighthouse CI gate. Will add `make perf-baseline` and threshold reference.
