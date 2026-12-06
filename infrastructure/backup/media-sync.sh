#!/usr/bin/env bash
# Weekly off-host sync of the MinIO media buckets (#2513).
#
#   media-sync.sh [-c backup.env]
#
# MinIO is reached from a throwaway rclone container attached to the docker
# network that etutor-minio lives on. The destination MEDIA_REMOTE MUST be an
# rclone "crypt" remote, otherwise the script refuses to run. Files deleted at
# the source are moved to "<MEDIA_REMOTE>-deleted/<date>" instead of being lost,
# and purged after MEDIA_TRASH_DAYS.
set -Eeuo pipefail
umask 077

SCRIPT_NAME="media-sync"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
. "$HERE/lib.sh"

CONFIG=""
while getopts "c:" opt; do
  case "$opt" in
    c) CONFIG="$OPTARG" ;;
    *) echo "usage: $0 [-c backup.env]" >&2; exit 2 ;;
  esac
done
load_config "$CONFIG"
: "${MEDIA_REMOTE:=}"
: "${MINIO_CONTAINER:=etutor-minio}"
: "${MINIO_NETWORK:=}"
: "${MINIO_ENDPOINT:=http://etutor-minio:9000}"
: "${MINIO_ACCESS_KEY:=}"
: "${MINIO_SECRET_KEY:=}"
: "${MEDIA_TRASH_DAYS:=35}"
: "${MEDIA_LOCK_FILE:=$BACKUP_DIR/.media-sync.lock}"

[ -n "$MEDIA_REMOTE" ] || die "MEDIA_REMOTE is not set (must be an rclone crypt remote, e.g. media-crypt:sira)"
[ -n "$MINIO_NETWORK" ] || die "MINIO_NETWORK is not set (docker inspect $MINIO_CONTAINER --format '{{range \$k,\$v := .NetworkSettings.Networks}}{{\$k}} {{end}}')"
[[ "$MEDIA_REMOTE" == *:* ]] || die "MEDIA_REMOTE must look like remote:path"

mkdir -p "$BACKUP_DIR"; chmod 700 "$BACKUP_DIR"
exec 9>"$MEDIA_LOCK_FILE"
flock -n 9 || die "another media-sync is already running"

trap hc_on_exit EXIT
hc_start

# --- refuse non-crypt destinations ---------------------------------------------------
REMOTE_NAME="${MEDIA_REMOTE%%:*}"
RTYPE="$(rclone_run listremotes --long | awk -v n="$REMOTE_NAME:" '$1==n {print $2}')"
if [ "$RTYPE" != "crypt" ]; then
  err "remote '$REMOTE_NAME' has type '${RTYPE:-unknown}', not 'crypt'; refusing to upload media unencrypted"
  exit 2
fi

# --- MinIO credentials (never put on a command line) -----------------------------------
if [ -z "$MINIO_ACCESS_KEY" ]; then
  MINIO_ACCESS_KEY="$(docker exec "$MINIO_CONTAINER" printenv MINIO_ROOT_USER 2>/dev/null || true)"
  MINIO_SECRET_KEY="$(docker exec "$MINIO_CONTAINER" printenv MINIO_ROOT_PASSWORD 2>/dev/null || true)"
fi
[ -n "$MINIO_ACCESS_KEY" ] && [ -n "$MINIO_SECRET_KEY" ] || die "no MinIO credentials (set MINIO_ACCESS_KEY/MINIO_SECRET_KEY or expose MINIO_ROOT_USER in the container)"
export RCLONE_CONFIG_SIRAMINIO_TYPE=s3 RCLONE_CONFIG_SIRAMINIO_PROVIDER=Minio \
       RCLONE_CONFIG_SIRAMINIO_ENDPOINT="$MINIO_ENDPOINT" \
       RCLONE_CONFIG_SIRAMINIO_ACCESS_KEY_ID="$MINIO_ACCESS_KEY" \
       RCLONE_CONFIG_SIRAMINIO_SECRET_ACCESS_KEY="$MINIO_SECRET_KEY"
# "-e NAME" without a value forwards the variable without exposing it in `ps`.
RCLONE_DOCKER_OPTS=(--network "$MINIO_NETWORK"
  -e RCLONE_CONFIG_SIRAMINIO_TYPE -e RCLONE_CONFIG_SIRAMINIO_PROVIDER
  -e RCLONE_CONFIG_SIRAMINIO_ENDPOINT -e RCLONE_CONFIG_SIRAMINIO_ACCESS_KEY_ID
  -e RCLONE_CONFIG_SIRAMINIO_SECRET_ACCESS_KEY)

mapfile -t BUCKETS < <(rclone_run lsd SIRAMINIO: | awk '{print $NF}')
[ "${#BUCKETS[@]}" -gt 0 ] || { err "no buckets found on MinIO"; exit 1; }
log "buckets: ${BUCKETS[*]}"

# Crypt remotes expose no hashes, so rclone compares size+modtime (no --checksum).
if [[ "$MEDIA_REMOTE" == *: ]]; then TRASH="${MEDIA_REMOTE}_deleted"; else TRASH="${MEDIA_REMOTE%/}-deleted"; fi
TODAY="$(date -u +%Y%m%d)"
FAILED=()
for b in "${BUCKETS[@]}"; do
  [[ "$b" =~ ^[A-Za-z0-9._-]+$ ]] || { err "unsafe bucket name '$b'"; FAILED+=("$b"); continue; }
  log "syncing $b"
  if ! rclone_run sync "SIRAMINIO:$b" "${MEDIA_REMOTE%/}/$b" \
        --backup-dir "$TRASH/$TODAY/$b" --transfers 4; then
    err "sync of $b failed"; FAILED+=("$b")
  fi
done

if [ "${#FAILED[@]}" -eq 0 ]; then
  rclone_run delete --min-age "${MEDIA_TRASH_DAYS}d" "$TRASH" || warn "trash purge failed (ignored)"
  log "media sync complete"
else
  err "media sync finished WITH FAILURES: ${FAILED[*]}"
  exit 1
fi
