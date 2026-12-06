#!/usr/bin/env bash
# Restore drill (#2513): prove a backup restores, WITHOUT touching the live DB.
#
#   pg-restore-drill.sh [-c backup.env] [-r RUN] [-d DBNAME] [--from-remote]
#
#   -r RUN           run directory or stamp (default: newest local run)
#   --from-remote    download + decrypt the newest remote archive instead
#   -d DBNAME        database to restore (default: first tenant_* in the manifest)
#
# A throwaway container (no network, tmpfs data dir) is started, the dump is
# restored into it, checks run, and everything is removed on exit.
# Exit 0 = PASS, 1 = FAIL, 2 = could not run.
set -Eeuo pipefail
umask 077

SCRIPT_NAME="restore-drill"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
. "$HERE/lib.sh"

CONFIG="" RUN_ARG="" DB="" FROM_REMOTE=0
while [ $# -gt 0 ]; do
  case "$1" in
    -c) CONFIG="$2"; shift 2 ;;
    -r) RUN_ARG="$2"; shift 2 ;;
    -d) DB="$2"; shift 2 ;;
    --from-remote) FROM_REMOTE=1; shift ;;
    *) echo "usage: $0 [-c backup.env] [-r RUN] [-d DBNAME] [--from-remote]" >&2; exit 2 ;;
  esac
done
load_config "$CONFIG"
: "${RESTORE_IMAGE:=pgvector/pgvector:pg16}"
: "${RESTORE_TMPFS_SIZE:=8g}"   # tmpfs only consumes RAM as it fills

CNAME="sira-restore-drill-$$"
TMP="" ; mkdir -p "$BACKUP_DIR"
# shellcheck disable=SC2329  # invoked via trap
cleanup() {
  local rc=$?
  trap - EXIT
  docker rm -f "$CNAME" >/dev/null 2>&1 || true
  [ -n "$TMP" ] && rm -rf "$TMP"
  # dead-man's-switch: success ping on PASS, /fail otherwise (only once started)
  if [ "${HC_STARTED:-0}" = 1 ]; then
    if [ "$rc" -eq 0 ]; then ping_hc ""; else ping_hc /fail; fi
  fi
  exit "$rc"
}
trap cleanup EXIT
hc_start

[[ "$RESTORE_IMAGE" =~ ^[A-Za-z0-9._/:@-]+$ ]] || die "bad RESTORE_IMAGE"

# --- locate the run --------------------------------------------------------------
if [ "$FROM_REMOTE" = 1 ]; then
  [ -n "$BACKUP_REMOTE" ] && [ -r "$BACKUP_PASSPHRASE_FILE" ] || die "--from-remote needs BACKUP_REMOTE and BACKUP_PASSPHRASE_FILE"
  free="$(free_gb "$BACKUP_DIR")"
  [ "$free" -ge "$MIN_FREE_GB" ] || die "only ${free} GB free in $BACKUP_DIR (< MIN_FREE_GB)"
  TMP="$(mktemp -d -p "$BACKUP_DIR" .drill.XXXXXX)"
  newest="$(rclone_run lsf --files-only --include 'sira-pg-*.tar.gpg' "$BACKUP_REMOTE" | sort | tail -n1)"
  [ -n "$newest" ] || die "no archive found at $BACKUP_REMOTE"
  log "downloading $newest"
  RCLONE_DOCKER_OPTS=(-v "$TMP:/out")
  rclone_run copyto "${BACKUP_REMOTE%/}/$newest" "/out/$newest"
  log "decrypting"
  gpg --batch --yes --pinentry-mode loopback --passphrase-file "$BACKUP_PASSPHRASE_FILE" -d "$TMP/$newest" | tar -C "$TMP" -xf -
  rm -f "$TMP/$newest"
  RUN_DIR="$(find "$TMP" -mindepth 1 -maxdepth 1 -type d | head -n1)"
elif [ -n "$RUN_ARG" ]; then
  if [ -d "$RUN_ARG" ]; then RUN_DIR="$RUN_ARG"; else RUN_DIR="$BACKUP_DIR/$RUN_ARG"; fi
else
  newest="$(find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -regextype posix-extended \
              -regex '.*/[0-9]{8}T[0-9]{6}Z' -printf '%f\n' | sort | tail -n1)"
  [ -n "$newest" ] || die "no local backup run in $BACKUP_DIR"
  RUN_DIR="$BACKUP_DIR/$newest"
fi
[ -f "${RUN_DIR:-}/MANIFEST" ] || die "no MANIFEST in '${RUN_DIR:-}'"
log "using run $RUN_DIR"

# manifest field helpers
mf_row() { awk -F'|' -v n="$1" '$1=="db" && $2==n {print; exit}' "$RUN_DIR/MANIFEST"; }
if [ -z "$DB" ]; then
  DB="$(awk -F'|' '$1=="db" && $3=="ok" && $2 ~ /^tenant_/ {print $2; exit}' "$RUN_DIR/MANIFEST")"
  [ -n "$DB" ] || DB="$(awk -F'|' '$1=="db" && $3=="ok" {print $2; exit}' "$RUN_DIR/MANIFEST")"
fi
[[ "$DB" =~ ^[A-Za-z0-9_]+$ ]] || die "database name '$DB' missing or not [A-Za-z0-9_]+"
DUMP="$RUN_DIR/$DB.dump"
[ -s "$DUMP" ] || die "no dump file $DUMP"
ROW="$(mf_row "$DB")"
IFS='|' read -r _ _ _ _ M_SHA M_ALEMBIC M_TABLES <<<"$ROW"

mf_major="$(awk -F= '$1=="server_major" {print $2}' "$RUN_DIR/MANIFEST")"
img_major="$(sed -n 's/.*pg\([0-9][0-9]*\).*/\1/p' <<<"$RESTORE_IMAGE" | head -n1)"
if [ -n "$mf_major" ] && [ -n "$img_major" ] && [ "$mf_major" != "$img_major" ]; then
  warn "backup is from Postgres $mf_major but RESTORE_IMAGE looks like $img_major"
fi

RESULTS=() ; FAIL=0
check() { # check <PASS|FAIL|INFO> <text>
  RESULTS+=("$1  $2"); [ "$1" = FAIL ] && FAIL=1
  return 0
}

if [ -n "${M_SHA:-}" ] && [ "$M_SHA" != "-" ]; then
  if [ "$(sha256sum "$DUMP" | awk '{print $1}')" = "$M_SHA" ]; then check PASS "dump sha256 matches MANIFEST"
  else check FAIL "dump sha256 differs from MANIFEST"; fi
fi

# --- throwaway server ------------------------------------------------------------
log "starting $CNAME ($RESTORE_IMAGE, no network, tmpfs)"
docker run -d --name "$CNAME" --network none \
  --tmpfs "/var/lib/postgresql/data:rw,size=$RESTORE_TMPFS_SIZE" \
  -e POSTGRES_PASSWORD=drill -e POSTGRES_HOST_AUTH_METHOD=trust \
  "$RESTORE_IMAGE" >/dev/null || die "cannot start restore container"

ready=0
for _ in $(seq 1 90); do
  # The entrypoint runs a temporary server first; the real one is the 2nd "ready".
  if [ "$(docker logs "$CNAME" 2>&1 | grep -c 'database system is ready to accept connections')" -ge 2 ] \
     && docker exec "$CNAME" psql -U postgres -AtXc 'SELECT 1' >/dev/null 2>&1; then ready=1; break; fi
  sleep 2
done
[ "$ready" = 1 ] || die "restore server not ready after 180s"
log "server ready"

dpsql() { docker exec -i "$CNAME" psql -U postgres -AtX "$@"; }

if [ -f "$RUN_DIR/globals.sql" ]; then
  gerr="$(dpsql <"$RUN_DIR/globals.sql" 2>&1 >/dev/null | grep -v 'already exists' | grep -c 'ERROR' || true)"
  check INFO "globals.sql applied ($gerr unexpected errors)"
else
  check INFO "no globals.sql in this run"
fi

dpsql -c "CREATE DATABASE \"$DB\"" >/dev/null
log "pg_restore $DB ($(stat -c %s "$DUMP") bytes)"
if docker exec -i "$CNAME" pg_restore -U postgres -d "$DB" --exit-on-error <"$DUMP"; then
  check PASS "pg_restore completed without errors"
else
  check FAIL "pg_restore reported errors"
fi

# --- checks ----------------------------------------------------------------------------
q() { dpsql -d "$DB" -c "$1" 2>/dev/null | head -n1 || true; }

alembic="$(q "SELECT version_num FROM alembic_version LIMIT 1")"
if [ -n "$alembic" ]; then
  if [ -n "${M_ALEMBIC:-}" ] && [ "$M_ALEMBIC" != "-" ] && [ "$M_ALEMBIC" != "$alembic" ]; then
    check FAIL "alembic_version $alembic != manifest $M_ALEMBIC"
  else check PASS "alembic_version = $alembic"; fi
else
  check INFO "no alembic_version table"
fi

tables="$(q "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE'")"
if [ -n "${M_TABLES:-}" ] && [ "$M_TABLES" != "-" ]; then
  if [ "$tables" = "$M_TABLES" ]; then check PASS "public table count $tables matches manifest"
  else check FAIL "public table count $tables != manifest $M_TABLES"; fi
else
  check INFO "public table count $tables (not recorded in manifest)"
fi

for t in users courses generated_content; do
  if [ "$(q "SELECT to_regclass('public.$t') IS NOT NULL")" = t ]; then
    check INFO "rows in $t: $(q "SELECT count(*) FROM public.$t")"
  fi
done

# --- report ------------------------------------------------------------------------------
echo
echo "===== RESTORE DRILL REPORT ====="
echo "run      : $RUN_DIR"
echo "database : $DB"
printf '%s\n' "${RESULTS[@]}"
if [ "$FAIL" = 0 ]; then echo "RESULT   : PASS"; else echo "RESULT   : FAIL"; fi
echo "================================"
exit "$FAIL"
