#!/bin/sh
# Update only the web UI (static files served by nginx). No container is restarted and the
# telephony backend is not touched. Usage: router-update-ui.sh <staging dir containing www/>
set -eu
BASE=${EC20_BASE:-/opt/asterisk-ec20-lan}
. "$BASE/.env"
HOST=${EC20_PUBLIC_HOST:?set EC20_PUBLIC_HOST in $BASE/.env}
STAGE=${1:?usage: router-update-ui.sh <staging dir>}
WWW="$BASE/panel-public/www"
[ -f "$STAGE/www/index.html" ] || { echo 'ABORT: staged www/index.html missing'; exit 1; }
[ -d "$WWW/assets" ] || { echo 'ABORT: panel v2 is not deployed here'; exit 1; }
for f in $(grep -o '/assets/[^"]*' "$STAGE/www/index.html"); do
  [ -f "$STAGE/www$f" ] || { echo "ABORT: staged build lacks $f"; exit 1; }
done
# Files are replaced inside the mounted directory (the bind mount follows the directory itself).
# New hashed assets first, index.html last, so every page load finds what it references.
cp "$STAGE"/www/assets/* "$WWW/assets/"
for f in favicon.svg theme-init.js index.html; do
  cp "$STAGE/www/$f" "$WWW/.$f.new"
  chmod a+r "$WWW/.$f.new"
  mv "$WWW/.$f.new" "$WWW/$f"
done
chmod -R a+rX "$WWW"
# A versioned upgrade keeps the prior assets available for rollback and still-open tabs.
if [ "${2:-}" != --keep-assets ]; then
  for f in "$WWW"/assets/*; do
    [ -f "$STAGE/www/assets/$(basename "$f")" ] || find "$f" -mtime +0 -exec rm -f {} \;
  done
fi
main=$(grep -o '/assets/index-[^"]*\.js' "$STAGE/www/index.html" | head -1)
curl -fsS -m 10 ${EC20_TLS_SELF_SIGNED:+-k} --resolve "$HOST:18080:$EC20_LAN_HOST" "https://$HOST:18080/" | grep -q "$main" \
  || { echo 'ABORT: nginx is not serving the new index.html'; exit 1; }
curl -fsS -m 10 -o /dev/null ${EC20_TLS_SELF_SIGNED:+-k} --resolve "$HOST:18080:$EC20_LAN_HOST" "https://$HOST:18080$main" \
  || { echo 'ABORT: new main script is not reachable'; exit 1; }
echo "web UI updated: $main ($(ls "$WWW/assets" | wc -l) asset files present)"
