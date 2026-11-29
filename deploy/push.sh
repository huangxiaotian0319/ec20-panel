#!/bin/sh
# Run on your computer: build the web UI, upload a staged copy of the repository to the router and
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
(cd "$ROOT/web" && npm ci --no-audit --no-fund >/dev/null && npm run build >/dev/null)
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
mkdir "$STAGE/s"
cp -R "$ROOT/backend" "$ROOT/deploy" "$ROOT/config" "$ROOT/watchdog" "$ROOT/compose.yaml" "$ROOT/Dockerfile" "$ROOT/Dockerfile.panel" "$STAGE/s/"
cp -R "$ROOT/web/dist" "$STAGE/s/www"
[ "$ACTION" != install ] || cp "$ROOT/.env" "$STAGE/s/.env"
rm -rf "$STAGE/s/backend/.devdata" "$STAGE/s/backend/dev_server.py"
find "$STAGE/s" -name __pycache__ -type d -prune -exec rm -rf {} +
COPYFILE_DISABLE=1 tar --no-xattrs -C "$STAGE/s" -czf "$STAGE/stage.tgz" .
scp -q "$STAGE/stage.tgz" "$TARGET:/tmp/ec20-stage.tgz"
ssh "$TARGET" "set -e; rm -rf $BASE-staging; mkdir -p $BASE-staging; tar -xzf /tmp/ec20-stage.tgz -C $BASE-staging; rm /tmp/ec20-stage.tgz; sh $BASE-staging/deploy/$ACTION.sh $BASE-staging"
