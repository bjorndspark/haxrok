#!/bin/sh
set -e

# Dev-only dep sync: the prod image installs deps at build time and has no
# bind-mounted lockfile, so syncing on every boot would just download the dev
# deps the build excluded. In dev the host lockfile is bind-mounted over the
# image's copy — skip the sync when it hasn't changed since the last stamp.
if [ "${ENVIRONMENT:-}" = "development" ]; then
  STAMP=".uv-sync-stamp"
  LOCK="uv.lock"
  SYNC_DEPS=no

  if [ -f "$STAMP" ] && [ -s "$LOCK" ]; then
    current_hash="$(sha256sum "$LOCK" 2>/dev/null | cut -d' ' -f1)"
    stamped_hash="$(cat "$STAMP" 2>/dev/null)"
    if [ -n "$current_hash" ] && [ "$current_hash" = "$stamped_hash" ]; then
      echo "[dev] uv.lock unchanged — skipping uv sync"
    else
      SYNC_DEPS=yes
    fi
  else
    SYNC_DEPS=yes
  fi

  if [ "$SYNC_DEPS" = yes ]; then
    # Frozen only: a stale lockfile is an error to fix (`uv.sh lock`), not
    # something to silently re-resolve at boot.
    echo "[dev] Syncing Python deps..."
    uv sync --frozen --extra dev
    sha256sum "$LOCK" 2>/dev/null | cut -d' ' -f1 > "$STAMP"
  fi
fi

# On a Linux host, scripts/agent/review.sh writes these folders as the user, and
# an earlier version of the server left them to root. Give them the owner of
# data/; app/core/owner.py does the same for what the server saves from now on.
# On macOS a container sees one owner everywhere, so nothing changes there.
if [ "$(id -u)" = 0 ]; then
  # The settings and defaults of app/core/config.py; a folder outside data/ is
  # left alone.
  for dir in "${DATASHEET_DIR:-data/datasheets}" "${SPICE_MODEL_DIR:-data/models}" \
    "${DEBUG_RUN_DIR:-data/runs}"; do
    case "$dir" in
      *..*) continue ;;
      data/?* | "$PWD"/data/?*) ;;
      *) continue ;;
    esac
    [ -d "$dir" ] || continue
    chown -Rh --reference=data "$dir" || echo "couldn't give $dir the owner of data/" >&2
  done
fi

exec "$@"
