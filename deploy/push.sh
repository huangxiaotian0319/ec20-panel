#!/bin/sh
# Run on your computer: build the web UI (or use the release build), upload a staged copy and
# start the installer or the updater there.
#   deploy/push.sh root@192.168.1.1 install     first installation (needs .env in the repository root)
#   deploy/push.sh root@192.168.1.1 update      update an existing installation (keeps its .env and data)
set -eu
TARGET=${1:?usage: push.sh <user@router> install|update}
ACTION=${2:?usage: push.sh <user@router> install|update}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
BASE=${EC20_BASE:-/opt/asterisk-ec20-lan}
case "$ACTION" in install|update) ;; *) echo 'action must be install or update' >&2; exit 2;; esac
[ "$ACTION" != install ] || [ -f "$ROOT/.env" ] || { echo 'copy .env.example to .env and edit it first' >&2; exit 1; }
WWW="$ROOT/www"
if [ -f "$ROOT/web/package.json" ]; then
  (cd "$ROOT/web" && npm ci --no-audit --no-fund >/dev/null && npm run build >/dev/null)
  WWW="$ROOT/web/dist"
fi
[ -s "$WWW/index.html" ] && [ -d "$WWW/assets" ] || { echo 'missing built web UI' >&2; exit 1; }
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
mkdir "$STAGE/s"
cp -R "$ROOT/backend" "$ROOT/deploy" "$ROOT/config" "$ROOT/watchdog" "$ROOT/compose.yaml" "$ROOT/Dockerfile" "$ROOT/Dockerfile.panel" "$STAGE/s/"
cp -R "$WWW" "$STAGE/s/www"
[ "$ACTION" != install ] || cp "$ROOT/.env" "$STAGE/s/.env"
rm -rf "$STAGE/s/backend/.devdata" "$STAGE/s/backend/dev_server.py"
find "$STAGE/s" -name __pycache__ -type d -prune -exec rm -rf {} +
COPYFILE_DISABLE=1 tar --no-xattrs -C "$STAGE/s" -czf "$STAGE/stage.tgz" .
# Keep earlier staging directories intact, including the updater needed for rollback.
ssh "$TARGET" "set -e; stage=\$(mktemp -d /tmp/ec20-stage.XXXXXX); echo \"staged at \$stage\"; tar -xozf - -C \"\$stage\"; EC20_BASE='$BASE' sh \"\$stage/deploy/$ACTION.sh\" \"\$stage\"" < "$STAGE/stage.tgz"
