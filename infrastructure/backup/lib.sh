#!/usr/bin/env bash
# Shared helpers for the Sira backup scripts (#2513). Sourced, never executed.
# shellcheck shell=bash

SCRIPT_NAME="${SCRIPT_NAME:-backup}"
DEFAULT_CONFIG="/home/deploy/sira-backup/backup.env"

log()  { printf '%s [%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$SCRIPT_NAME" "$*"; }
warn() { log "WARN: $*"; }
err()  { log "ERROR: $*" >&2; }
die()  { err "$*"; exit 2; }

# load_config <path|""> : source the env file. A missing explicit file is fatal;
# a missing default file only warns (everything has a default).
load_config() {
  local cfg="${1:-}"
  if [ -n "$cfg" ]; then
    [ -r "$cfg" ] || die "config file not readable: $cfg"
  elif [ -r "$DEFAULT_CONFIG" ]; then
    cfg="$DEFAULT_CONFIG"
  else
    warn "no config at $DEFAULT_CONFIG, using built-in defaults"
    cfg=""
  fi
  if [ -n "$cfg" ]; then
    # The env file is trusted (chmod 600, owned by the deploy user).
    # shellcheck disable=SC1090
    . "$cfg"
  fi
  : "${PG_CONTAINER:=etutor-postgres}"
  : "${PG_USER:=postgres}"
  : "${BACKUP_DIR:=/home/deploy/backups/pg}"
  : "${LOCAL_RETENTION_DAYS:=7}"
  : "${MIN_FREE_GB:=5}"
  : "${BACKUP_REMOTE:=}"
  : "${RCLONE_CONFIG:=/home/deploy/sira-backup/rclone.conf}"
  : "${RCLONE_IMAGE:=rclone/rclone:1.76.0}"
  : "${REMOTE_RETENTION_DAYS:=35}"
  : "${BACKUP_PASSPHRASE_FILE:=}"
  : "${HEALTHCHECK_URL:=}"
  : "${EXCLUDE_DBS:=postgres}"
}

# --- dead man's switch ------------------------------------------------------
HC_STARTED=0
# ping_hc [suffix]: never fails the caller.
ping_hc() {
  [ -n "${HEALTHCHECK_URL:-}" ] || return 0
  curl -fsS -m 10 --retry 3 -o /dev/null "${HEALTHCHECK_URL}${1:-}" \
    || warn "healthcheck ping ${1:-/} failed (ignored)"
  return 0
}
hc_start() { HC_STARTED=1; ping_hc /start; }
# EXIT trap: success ping on rc 0, /fail otherwise (only once started).
# shellcheck disable=SC2329  # invoked via trap in the callers
hc_on_exit() {
  local rc=$?
  trap - EXIT
  if [ "$HC_STARTED" = 1 ]; then
    if [ "$rc" -eq 0 ]; then ping_hc ""; else ping_hc /fail; fi
  fi
  exit "$rc"
}

# free_gb <path> : whole GB available on the filesystem holding path.
free_gb() { df -Pk "$1" | awk 'NR==2 {print int($4/1048576)}'; }

# rclone_run <rclone args...> : throwaway container, config mounted read-only.
# Extra docker options can be passed through the RCLONE_DOCKER_OPTS array.
rclone_run() {
  [ -r "$RCLONE_CONFIG" ] || die "RCLONE_CONFIG not readable: $RCLONE_CONFIG"
  docker run --rm --user "$(id -u):$(id -g)" \
    -v "$RCLONE_CONFIG:/config/rclone/rclone.conf:ro" \
    "${RCLONE_DOCKER_OPTS[@]}" "$RCLONE_IMAGE" "$@"
}
RCLONE_DOCKER_OPTS=()
