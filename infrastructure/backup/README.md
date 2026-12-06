# Sira backups (#2513)

Nightly logical Postgres backups of **every** database on the shared
`etutor-postgres`, an encrypted off-host copy, a restore drill, and a weekly
off-host sync of the MinIO media buckets.

| File | Purpose |
|------|---------|
| `pg-backup.sh` | Nightly `pg_dump -Fc` of every DB + `globals.sql` + `MANIFEST`; tar, gpg-AES256 encrypt, upload with rclone |
| `pg-restore-drill.sh` | Restores a backup into a throwaway, network-less container and checks it |
| `media-sync.sh` | Weekly rclone sync of the MinIO buckets to an encrypted (crypt) remote |
| `lib.sh` | Shared helpers (sourced) |
| `backup.env.example` | Every setting, placeholders only |
| `tests/run-tests.sh` | Docker-free logic tests (`bash infrastructure/backup/tests/run-tests.sh`) |

Databases are listed at run time (`pg_database`), so new tenants are included
automatically. `postgres` is excluded via `EXCLUDE_DBS`.

## OWNER DECISION: where do off-host copies go?

The destination is **not chosen yet**. It is just an rclone remote, so any
provider works (object storage at a *different* provider than the VPS is the
point). Until `BACKUP_REMOTE` is set the backup is local-only and logs a loud
warning every run: losing the host still loses every tenant and its backups.

## Install on the production host (as the `deploy` user)

```bash
ssh deploy@94.250.201.110
mkdir -p /home/deploy/sira-backup && chmod 700 /home/deploy/sira-backup
# from your workstation, copy the whole directory (scripts need lib.sh):
#   scp -r infrastructure/backup/*.sh infrastructure/backup/backup.env.example deploy@94.250.201.110:/home/deploy/sira-backup/
cd /home/deploy/sira-backup
chmod 700 *.sh
cp backup.env.example backup.env && chmod 600 backup.env
$EDITOR backup.env
```

Requirements on the host: `docker` (deploy user in the `docker` group), `gpg`,
`flock`, `curl`. Nothing else; rclone runs in a container.

### Passphrase (encryption)

```bash
head -c 48 /dev/urandom | base64 > /home/deploy/sira-backup/passphrase
chmod 600 /home/deploy/sira-backup/passphrase
cat /home/deploy/sira-backup/passphrase     # store this in the owner's password manager NOW
```

**Without this passphrase the off-host backups cannot be read.** A copy that
lives only on the server dies with the server. Set
`BACKUP_PASSPHRASE_FILE` in `backup.env`; the script refuses to upload if it is
missing and never uploads plaintext.

### rclone remote (provider is the owner's choice)

```bash
docker run --rm -it --user "$(id -u):$(id -g)" \
  -v /home/deploy/sira-backup:/config/rclone rclone/rclone:1.76.0 config
```

This writes `/home/deploy/sira-backup/rclone.conf`; `chmod 600` it.
Create a plain remote for the DB archives (they are already gpg-encrypted),
e.g. `offsite`, then set `BACKUP_REMOTE=offsite:sira-backups/prod`.
For media, create a **crypt** remote layered on a plain one (e.g.
`media-crypt` wrapping `offsite:sira-media`) and set `MEDIA_REMOTE=media-crypt:`.
`media-sync.sh` refuses any non-crypt remote.

The rclone config is mounted **read-only** into the throwaway container, so use
remotes with static credentials (S3-compatible, B2, SFTP). OAuth remotes (Google
Drive, OneDrive, Dropbox) rewrite `rclone.conf` to refresh tokens and are not
supported. After setup, test with `rclone lsd offsite:` through the same image.

## First manual run

```bash
/home/deploy/sira-backup/pg-backup.sh          # uses /home/deploy/sira-backup/backup.env
ls -la /home/deploy/backups/pg/*/
cat /home/deploy/backups/pg/*/MANIFEST
```

From a workstation: `make prod-backup`.

The script aborts **before writing** if less than `MIN_FREE_GB` is free
(a full disk mid-write is what corrupted acme.json on staging), takes a lock so
runs cannot overlap, keeps `LOCAL_RETENTION_DAYS` of runs (always at least the
newest 2, never the run just written, and never prunes after a failed run),
and prunes remote archives older than `REMOTE_RETENTION_DAYS` only after a
successful upload. If one database fails the others are still dumped, and the
script exits non-zero and pings `/fail`.

Retention is flat (`REMOTE_RETENTION_DAYS`, default 35 days of nightlies); a
separate weekly tier is not built.

## Restore drill (proves a backup is usable)

```bash
/home/deploy/sira-backup/pg-restore-drill.sh                 # newest local run, first tenant_*
/home/deploy/sira-backup/pg-restore-drill.sh -d tenant_xyz   # a specific DB
/home/deploy/sira-backup/pg-restore-drill.sh --from-remote   # download + decrypt newest remote archive
```

From a workstation: `make prod-restore-drill`. It never touches the live
container: it starts `pgvector/pgvector:pg16` with `--network none` and a tmpfs
data dir (`RESTORE_TMPFS_SIZE`, RAM only as it fills; lower it on small hosts),
restores, compares alembic revision and table count with the MANIFEST, prints row
counts of `users`/`courses`/`generated_content`, prints PASS/FAIL, and always
removes the container and temp files. Run it once now, both local and
`--from-remote`, before trusting the setup.

## Cron (deploy user: `crontab -e`)

```cron
# nightly logical backup + off-host copy, 01:30 UTC
30 1 * * *  /home/deploy/sira-backup/pg-backup.sh   >> /home/deploy/sira-backup/backup.log 2>&1
# weekly media sync, Sunday 03:30 UTC
30 3 * * 0  /home/deploy/sira-backup/media-sync.sh  >> /home/deploy/sira-backup/media.log 2>&1
# monthly restore drill from the OFF-HOST copy, 1st at 05:00 UTC.
# Until BACKUP_REMOTE is set, drop --from-remote (it exits 2 without a remote).
0 5 1 * *   /home/deploy/sira-backup/pg-restore-drill.sh --from-remote >> /home/deploy/sira-backup/drill.log 2>&1
```

Cap the logs (e.g. logrotate or `tail -n 2000` in a weekly cron); the staging
host has already filled its disk from uncapped logs.

## Dead man's switch

Create a check in any service that offers heartbeat URLs (healthchecks.io style:
`URL/start`, `URL`, `URL/fail`), with a period of 1 day and a grace of a few
hours, and notify the same channel as the uptime monitor (#2810). Put the URL
in `HEALTHCHECK_URL`. The scripts ping `/start` first, the URL on success,
`/fail` on any failure after start (config errors and lock conflicts exit before
the start ping and send nothing), and a missing ping (host down, cron dead, script never
started) is what alerts you. Ping failures never fail a backup. Use one check
per script (pg-backup, media-sync, drill) via separate env files (`-c`).

## Staging host

Same scripts. Install under the same path on `167.86.115.58` and override in
`backup.env`: `PG_CONTAINER` (check `docker ps`), `BACKUP_REMOTE=...staging`,
and a different `HEALTHCHECK_URL`. Run the drill there first.

## MinIO media sync

Find the network of the MinIO container and put it in `MINIO_NETWORK`:

```bash
docker inspect etutor-minio --format '{{range $k,$v := .NetworkSettings.Networks}}{{$k}} {{end}}'
```

Credentials default to `MINIO_ROOT_USER` / `MINIO_ROOT_PASSWORD` read from the
container (never put on a command line). Files deleted at the source are moved
to `<remote>:_deleted/<date>` (bare remote such as `media-crypt:`) or `<MEDIA_REMOTE>-deleted/<date>` (remote with a path) and purged after `MEDIA_TRASH_DAYS`, so an
accidental bucket wipe does not propagate.

## Restoring a tenant for real

**Never `pg_restore` over a live database.**

1. Get the dump: a local run dir, or `pg-restore-drill.sh --from-remote` style
   download + `gpg -d archive.tar.gpg | tar -x`.
2. Restore into a **new** name on the live server:
   ```bash
   docker exec etutor-postgres createdb -U postgres tenant_xyz_restored
   docker exec -i etutor-postgres pg_restore -U postgres -d tenant_xyz_restored --no-owner < tenant_xyz.dump
   ```
   (roles from `globals.sql` only if they are missing; check with `\du`.)
3. Verify: alembic revision, table count against the MANIFEST, row counts, a
   query that needs the data.
4. Maintenance window: stop that tenant's **backend and celery** containers,
   then swap names (`ALTER DATABASE tenant_xyz RENAME TO tenant_xyz_old;`
   `ALTER DATABASE tenant_xyz_restored RENAME TO tenant_xyz;`; terminate leftover
   connections first), start the containers, smoke-test, keep `_old` until sure.
