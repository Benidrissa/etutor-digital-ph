#!/usr/bin/env bash
# Nightly logical backup of every database on the shared Postgres (#2513).
#
#   pg-backup.sh [-c /path/to/backup.env]
#
# Runs as the non-root deploy user (member of the docker group). See README.md.
# Exit codes: 0 ok, 1 at least one database/upload failed, 2 config/guard abort.
set -Eeuo pipefail
umask 077

SCRIPT_NAME="pg-backup"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
. "$HERE/lib.sh"

CONFIG=""
while getopts "c:h" opt; do
  case "$opt" in
    c) CONFIG="$OPTARG" ;;
    *) echo "usage: $0 [-c backup.env]" >&2; exit 2 ;;
  esac
done
load_config "$CONFIG"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
RUN_DIR="$BACKUP_DIR/$STAMP"
STAGING="$BACKUP_DIR/.staging"
FAILED=()

# --- config validation (before anything is written) ---------------------------
if [ -n "$BACKUP_REMOTE" ]; then
  [ -n "$BACKUP_PASSPHRASE_FILE" ] && [ -r "$BACKUP_PASSPHRASE_FILE" ] \
    || die "BACKUP_REMOTE is set but BACKUP_PASSPHRASE_FILE is missing/unreadable; refusing to upload (never plaintext)"
  [ -s "$BACKUP_PASSPHRASE_FILE" ] || die "BACKUP_PASSPHRASE_FILE is empty"
  command -v gpg >/dev/null || die "gpg not installed"
else
  warn "BACKUP_REMOTE is empty: LOCAL-ONLY backup. Losing this host loses every tenant AND its backups."
fi

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

# --- overlap lock -------------------------------------------------------------
exec 9>"$BACKUP_DIR/.lock"
flock -n 9 || die "another pg-backup is already running"

trap hc_on_exit EXIT
hc_start

# --- disk guard: a full disk mid-write corrupted staging's acme.json ---------
FREE="$(free_gb "$BACKUP_DIR")"
if [ "$FREE" -lt "$MIN_FREE_GB" ]; then
  err "only ${FREE} GB free in $BACKUP_DIR (< MIN_FREE_GB=$MIN_FREE_GB); aborting before writing anything"
  exit 2
fi
log "free space ${FREE} GB (min $MIN_FREE_GB); starting run $STAMP"

pg() { docker exec "$PG_CONTAINER" psql -U "$PG_USER" -AtX "$@"; }

mkdir -p "$RUN_DIR"
chmod 700 "$RUN_DIR"

SERVER_VERSION="$(pg -c 'SHOW server_version')" || { err "cannot reach $PG_CONTAINER"; exit 1; }
log "server $SERVER_VERSION"

DBLIST="$(pg -c "SELECT datname FROM pg_database WHERE datallowconn AND NOT datistemplate ORDER BY 1")" \
  || { err "cannot list databases"; exit 1; }
mapfile -t ALL_DBS <<<"$DBLIST"
DBS=()
for d in "${ALL_DBS[@]}"; do
  [ -n "$d" ] || continue
  skip=0
  for x in $EXCLUDE_DBS; do [ "$d" = "$x" ] && skip=1; done
  [ "$skip" = 1 ] || DBS+=("$d")
done
[ "${#DBS[@]}" -gt 0 ] || { err "no databases to back up"; exit 1; }
log "databases: ${DBS[*]}"

# --- roles / globals -----------------------------------------------------------
if docker exec "$PG_CONTAINER" pg_dumpall -U "$PG_USER" --globals-only >"$RUN_DIR/globals.sql.partial" \
   && [ -s "$RUN_DIR/globals.sql.partial" ]; then
  mv "$RUN_DIR/globals.sql.partial" "$RUN_DIR/globals.sql"
  log "globals.sql written"
else
  rm -f "$RUN_DIR/globals.sql.partial"
  err "globals dump failed"
  FAILED+=("globals")
fi

# --- one database ----------------------------------------------------------------
dump_one() {
  local db="$1" part final
  [[ "$db" =~ ^[A-Za-z0-9_.-]+$ ]] || { err "unsafe database name '$db'"; return 1; }
  part="$RUN_DIR/$db.dump.partial"
  final="$RUN_DIR/$db.dump"
  if ! docker exec "$PG_CONTAINER" pg_dump -U "$PG_USER" -Fc "$db" >"$part"; then
    err "pg_dump failed for $db"; rm -f "$part"; return 1
  fi
  if [ ! -s "$part" ]; then
    err "dump of $db is empty"; rm -f "$part"; return 1
  fi
  if ! docker exec -i "$PG_CONTAINER" pg_restore --list <"$part" >/dev/null; then
    err "dump of $db is not readable by pg_restore"; rm -f "$part"; return 1
  fi
  mv "$part" "$final"
  return 0
}

MANIFEST_ROWS=()
for db in "${DBS[@]}"; do
  log "dumping $db"
  if dump_one "$db"; then
    f="$RUN_DIR/$db.dump"
    bytes="$(stat -c %s "$f")"
    sha="$(sha256sum "$f" | awk '{print $1}')"
    alembic="$(pg -d "$db" -c "SELECT version_num FROM alembic_version LIMIT 1" 2>/dev/null | head -n1 || true)"
    tables="$(pg -d "$db" -c "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE'" 2>/dev/null | head -n1 || true)"
    MANIFEST_ROWS+=("db|$db|ok|$bytes|$sha|${alembic:--}|${tables:--}")
    log "ok $db ($bytes bytes)"
  else
    FAILED+=("$db")
    MANIFEST_ROWS+=("db|$db|FAILED|0|-|-|-")
  fi
done

# --- manifest ----------------------------------------------------------------------
{
  echo "# Sira pg backup manifest (#2513)"
  echo "stamp=$STAMP"
  echo "server_version=$SERVER_VERSION"
  echo "server_major=${SERVER_VERSION%%.*}"
  echo "container=$PG_CONTAINER"
  echo "failed=${FAILED[*]:-}"
  echo "# db|name|status|bytes|sha256|alembic_version|public_tables"
  printf '%s\n' "${MANIFEST_ROWS[@]}"
  if [ -f "$RUN_DIR/globals.sql" ]; then
    echo "globals|globals.sql|ok|$(stat -c %s "$RUN_DIR/globals.sql")|$(sha256sum "$RUN_DIR/globals.sql" | awk '{print $1}')|-|-"
  fi
} >"$RUN_DIR/MANIFEST"
chmod 600 "$RUN_DIR"/* || true

# --- off-host copy -------------------------------------------------------------------
if [ -n "$BACKUP_REMOTE" ]; then
  upload_ok=0
  rm -rf "$STAGING"; mkdir -p "$STAGING"; chmod 700 "$STAGING"
  ARCHIVE="$STAGING/sira-pg-$STAMP.tar.gpg"
  log "encrypting + uploading to $BACKUP_REMOTE"
  if tar -C "$BACKUP_DIR" -cf - "$STAMP" \
     | gpg --batch --yes --pinentry-mode loopback --passphrase-file "$BACKUP_PASSPHRASE_FILE" \
           --symmetric --cipher-algo AES256 --compress-algo none -o "$ARCHIVE" \
     && [ -s "$ARCHIVE" ]; then
    RCLONE_DOCKER_OPTS=(-v "$STAGING:/data:ro")
    if rclone_run copyto "/data/$(basename "$ARCHIVE")" "${BACKUP_REMOTE%/}/$(basename "$ARCHIVE")"; then
      upload_ok=1
      log "upload ok"
    else
      err "upload failed"
    fi
  else
    err "archive/encrypt failed"
  fi
  rm -rf "$STAGING"
  if [ "$upload_ok" = 1 ]; then
    # Prune remote only after a successful upload.
    RCLONE_DOCKER_OPTS=()
    rclone_run delete --min-age "${REMOTE_RETENTION_DAYS}d" --include "sira-pg-*.tar.gpg" "$BACKUP_REMOTE" \
      || warn "remote prune failed (ignored)"
  else
    FAILED+=("upload")
  fi
fi

# --- local retention -----------------------------------------------------------------
# Runs on every run (a permanently failing DB must not stop pruning and fill the
# disk). Always kept: the run just written and the newest 2 GOOD runs (a run
# whose MANIFEST lists failures is not good; a run without MANIFEST counts good).
CUTOFF="$(date -u -d "-${LOCAL_RETENTION_DAYS} days" +%Y%m%dT%H%M%SZ)"
mapfile -t RUNS < <(find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -regextype posix-extended \
                      -regex '.*/[0-9]{8}T[0-9]{6}Z' -printf '%f\n' | sort -r)
good=0
for r in "${RUNS[@]}"; do
  if [ -f "$BACKUP_DIR/$r/MANIFEST" ] && ! grep -qx 'failed=' "$BACKUP_DIR/$r/MANIFEST"; then
    is_good=0   # MANIFEST lists failures
  else
    is_good=1
  fi
  [ "$is_good" = 1 ] && good=$((good + 1))
  [ "$r" = "$STAMP" ] && continue                      # never prune the run just written
  [ "$is_good" = 1 ] && [ "$good" -le 2 ] && continue  # keep the newest 2 good runs
  if [[ "$r" < "$CUTOFF" ]]; then
    log "pruning old run $r"
    rm -rf "${BACKUP_DIR:?}/$r"
  fi
done

if [ "${#FAILED[@]}" -gt 0 ]; then
  err "run $STAMP finished WITH FAILURES: ${FAILED[*]}"
  exit 1
fi
log "run $STAMP complete"
