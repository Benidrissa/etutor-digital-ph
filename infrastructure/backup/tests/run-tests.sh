#!/usr/bin/env bash
# shellcheck disable=SC2016,SC2012,SC2034  # test snippets are eval-ed from single quotes
# Docker-free logic tests for the backup scripts (#2513).
# Uses a fake `docker` and `curl` first on PATH. Run: bash infrastructure/backup/tests/run-tests.sh
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BK="$(cd "$HERE/.." && pwd)"
W="$(mktemp -d)"
trap 'rm -rf "$W"' EXIT
mkdir -p "$W/bin"
PASS=0; FAILN=0
ok()   { PASS=$((PASS+1)); echo "  ok   - $1"; }
nok()  { FAILN=$((FAILN+1)); echo "  FAIL - $1"; }
t()    { if eval "$2"; then ok "$1"; else nok "$1"; fi; }

# ---- fake docker -------------------------------------------------------------
cat >"$W/bin/docker" <<'FAKE'
#!/usr/bin/env bash
echo "docker $*" >>"$FAKE_LOG"
case "$1" in
  exec)
    shift; [ "${1:-}" = "-i" ] && shift; shift   # container
    cmd="$1"; shift
    case "$cmd" in
      psql)
        sql=""; db=""
        while [ $# -gt 0 ]; do case "$1" in -c) sql="$2"; shift 2;; -d) db="$2"; shift 2;; *) shift;; esac; done
        case "$sql" in
          *pg_database*) printf 'postgres\ntenant_a\ntenant_b\nsira_reseller\n' ;;
          "SHOW server_version") echo "16.4" ;;
          *alembic_version*) [ "$db" = sira_reseller ] && exit 1; echo "rev_$db" ;;
          *information_schema*) echo 12 ;;
        esac ;;
      pg_dump)
        db="${*: -1}"
        [ "$db" = "${FAKE_FAIL_DB:-}" ] && { echo boom >&2; exit 1; }
        [ "$db" = "${FAKE_EMPTY_DB:-}" ] && exit 0
        echo "PGDMP fake dump of $db" ;;
      pg_dumpall) echo "CREATE ROLE app;" ;;
      pg_restore) cat >/dev/null ;;
    esac ;;
  logs) printf 'database system is ready to accept connections\ndatabase system is ready to accept connections\n' ;;
  run)
    # If an archive is being uploaded, record whether its bytes look like plaintext.
    for a in "$@"; do
      case "$a" in
        *:/data:ro) f="$(ls "${a%%:*}"/*.tar.gpg 2>/dev/null | head -n1)"
                    if [ -n "$f" ]; then
                      if grep -aq "PGDMP" "$f"; then echo "ARCHIVE_PLAINTEXT" >>"$FAKE_LOG"; else echo "ARCHIVE_ENCRYPTED" >>"$FAKE_LOG"; fi
                      gpg --batch --pinentry-mode loopback --passphrase-file "$FAKE_PASS" -d "$f" 2>/dev/null | tar -t >>"$FAKE_LOG"
                    fi ;;
      esac
    done ;;
esac
FAKE
cat >"$W/bin/curl" <<'FAKE'
#!/usr/bin/env bash
echo "curl ${*: -1}" >>"$FAKE_PINGS"
FAKE
chmod +x "$W/bin/"*
export PATH="$W/bin:$PATH" FAKE_LOG="$W/docker.log" FAKE_PINGS="$W/pings.log"
: >"$FAKE_LOG"; : >"$FAKE_PINGS"

mkcfg() { # mkcfg <file> [extra lines]
  { echo "BACKUP_DIR=$W/bk"; echo "HEALTHCHECK_URL=http://hc.invalid/uuid"; echo "RCLONE_CONFIG=$W/rclone.conf"
    shift; printf '%s\n' "$@"; } >"$W/cfg"
}
touch "$W/rclone.conf"

echo "[1] happy path, local only"
mkcfg x
out="$("$BK/pg-backup.sh" -c "$W/cfg" 2>&1)"; rc=$?
run="$(ls -d "$W"/bk/2*Z | tail -n1)"
t "exit 0" '[ $rc -eq 0 ]'
t "dumps for tenant_a, tenant_b, sira_reseller; not postgres" '[ -s "$run/tenant_a.dump" ] && [ -s "$run/tenant_b.dump" ] && [ -s "$run/sira_reseller.dump" ] && [ ! -e "$run/postgres.dump" ]'
t "globals.sql + MANIFEST" '[ -s "$run/globals.sql" ] && grep -q "^db|tenant_a|ok|" "$run/MANIFEST"'
t "manifest has alembic version and sha" 'grep -q "^db|tenant_a|ok|[0-9]*|[0-9a-f]\{64\}|rev_tenant_a|12" "$run/MANIFEST"'
t "no .partial left" '! ls "$run" | grep -q partial'
t "dir mode 700, file mode 600" '[ "$(stat -c %a "$run")" = 700 ] && [ "$(stat -c %a "$run/MANIFEST")" = 600 ]'
t "local-only warning printed" 'grep -q "LOCAL-ONLY" <<<"$out"'
t "pings start then success" '[ "$(cat "$FAKE_PINGS")" = "$(printf "curl http://hc.invalid/uuid/start\ncurl http://hc.invalid/uuid")" ]'

echo "[2] one database fails"
rm -rf "$W/bk"; : >"$FAKE_PINGS"
FAKE_FAIL_DB=tenant_b "$BK/pg-backup.sh" -c "$W/cfg" >"$W/out" 2>&1; rc=$?
run="$(ls -d "$W"/bk/2*Z | tail -n1)"
t "exit non-zero" '[ $rc -ne 0 ]'
t "other dumps still written" '[ -s "$run/tenant_a.dump" ] && [ -s "$run/sira_reseller.dump" ] && [ ! -e "$run/tenant_b.dump" ]'
t "manifest marks failure" 'grep -q "^db|tenant_b|FAILED" "$run/MANIFEST"'
t "/fail pinged" 'tail -n1 "$FAKE_PINGS" | grep -q "/fail$"'
rm -rf "$W/bk"
FAKE_EMPTY_DB=tenant_a "$BK/pg-backup.sh" -c "$W/cfg" >"$W/out" 2>&1; rc=$?
t "empty dump counts as failure" '[ $rc -ne 0 ] && grep -q "is empty" "$W/out"'

echo "[3] MIN_FREE_GB guard"
rm -rf "$W/bk"; mkcfg x "MIN_FREE_GB=999999999"
"$BK/pg-backup.sh" -c "$W/cfg" >"$W/out" 2>&1; rc=$?
t "aborts non-zero" '[ $rc -ne 0 ] && grep -q "aborting before writing" "$W/out"'
t "nothing written" '[ -z "$(ls "$W"/bk | grep Z)" ]'

echo "[4] retention"
rm -rf "$W/bk"; mkcfg x "LOCAL_RETENTION_DAYS=7"
mkdir -p "$W"/bk/{20200101T010000Z,20200102T010000Z,20200103T010000Z,20200104T010000Z}
"$BK/pg-backup.sh" -c "$W/cfg" >"$W/out" 2>&1
t "old runs pruned beyond newest 2" '[ ! -d "$W/bk/20200101T010000Z" ] && [ ! -d "$W/bk/20200102T010000Z" ]'
t "newest 2 kept (new run + 20200104), 20200103 pruned" '[ -d "$W/bk/20200104T010000Z" ] && [ ! -d "$W/bk/20200103T010000Z" ] && [ "$(ls "$W"/bk | grep -c Z)" -eq 2 ]'
rm -rf "$W/bk"; mkdir -p "$W"/bk/{20200101T010000Z,20200102T010000Z,20200103T010000Z}
FAKE_FAIL_DB=tenant_a "$BK/pg-backup.sh" -c "$W/cfg" >"$W/out" 2>&1
t "failed run: newest 2 good kept, older pruned" '[ ! -d "$W/bk/20200101T010000Z" ] && [ -d "$W/bk/20200102T010000Z" ] && [ -d "$W/bk/20200103T010000Z" ]'

echo "[5] upload guard + encrypted upload"
rm -rf "$W/bk"; mkcfg x "BACKUP_REMOTE=offsite:bk/prod"
"$BK/pg-backup.sh" -c "$W/cfg" >"$W/out" 2>&1; rc=$?
t "refuses remote without passphrase file" '[ $rc -ne 0 ] && grep -q "never plaintext" "$W/out" && [ ! -d "$W/bk/.lock" ]'
echo "s3cret-test" >"$W/pass"; export FAKE_PASS="$W/pass"; : >"$FAKE_LOG"
mkcfg x "BACKUP_REMOTE=offsite:bk/prod" "BACKUP_PASSPHRASE_FILE=$W/pass"
"$BK/pg-backup.sh" -c "$W/cfg" >"$W/out" 2>&1; rc=$?
t "upload run exits 0" '[ $rc -eq 0 ]'
t "rclone copyto of a .tar.gpg to the remote" 'grep -q "copyto /data/sira-pg-.*\.tar\.gpg offsite:bk/prod/sira-pg-.*\.tar\.gpg" "$FAKE_LOG"'
t "uploaded archive is encrypted and decrypts to the run dir" 'grep -q ARCHIVE_ENCRYPTED "$FAKE_LOG" && ! grep -q ARCHIVE_PLAINTEXT "$FAKE_LOG" && grep -q "MANIFEST" "$FAKE_LOG"'
t "config mounted read-only" 'grep -q "rclone.conf:/config/rclone/rclone.conf:ro" "$FAKE_LOG"'
t "remote prune runs after upload" 'grep -q "delete --min-age 35d" "$FAKE_LOG"'
t "staging removed" '[ ! -e "$W/bk/.staging" ]'

echo "[6] media-sync refuses non-crypt"
mkcfg x "MEDIA_REMOTE=offsite:media" "MINIO_NETWORK=net"
"$BK/media-sync.sh" -c "$W/cfg" >"$W/out" 2>&1; rc=$?
t "refuses (fake rclone reports no crypt type)" '[ $rc -ne 0 ] && grep -q "not .crypt." "$W/out"'

echo "[7] restore drill (fake container)"
rm -rf "$W/bk"; mkcfg x
"$BK/pg-backup.sh" -c "$W/cfg" >/dev/null 2>&1; : >"$FAKE_LOG"
"$BK/pg-restore-drill.sh" -c "$W/cfg" >"$W/out" 2>&1; rc=$?
t "drill passes on a fresh backup, picks tenant_a" '[ $rc -eq 0 ] && grep -q "database : tenant_a" "$W/out" && grep -q "RESULT   : PASS" "$W/out"'
t "restore container is isolated and removed" 'grep -q -- "--network none" "$FAKE_LOG" && grep -q "rm -f sira-restore-drill" "$FAKE_LOG"'
echo tamper >>"$(ls -d "$W"/bk/2*Z | tail -n1)/tenant_a.dump"
"$BK/pg-restore-drill.sh" -c "$W/cfg" >"$W/out" 2>&1; rc=$?
t "drill fails when the dump no longer matches the manifest" '[ $rc -eq 1 ] && grep -q "RESULT   : FAIL" "$W/out"'

echo
echo "passed=$PASS failed=$FAILN"
[ "$FAILN" -eq 0 ]
