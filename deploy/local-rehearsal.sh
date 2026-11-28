#!/bin/sh
# Local rehearsal: the production nginx.conf in front of a local dev backend, served as
# https://panel.example.com:18080 on 127.0.0.1 with a self-signed certificate.
# Only listen addresses, file paths and the backend port differ from production.
#
#   EC20_DEV_DATA=/tmp/ec20-rehearsal/devdata python3 backend/dev_server.py --port 18082 --secure-cookies
#   sh deploy/local-rehearsal.sh            # foreground; Ctrl-C to stop
#   curl -k --resolve panel.example.com:18080:127.0.0.1 https://panel.example.com:18080/api/session
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
RUN=${EC20_REHEARSAL_DIR:-/tmp/ec20-rehearsal}
BACKEND_PORT=${EC20_REHEARSAL_BACKEND_PORT:-18082}
MIME=${EC20_REHEARSAL_MIME:-/opt/homebrew/etc/nginx/mime.types}
[ -f "$ROOT/web/dist/index.html" ] || { echo 'build the UI first: (cd web && npm run build)'; exit 1; }
mkdir -p "$RUN/tmp"
[ -f "$RUN/privkey.pem" ] || openssl req -x509 -newkey rsa:2048 -nodes -days 7 -subj '/CN=panel.example.com' \
  -addext 'subjectAltName=DNS:panel.example.com' -keyout "$RUN/privkey.pem" -out "$RUN/fullchain.pem" 2>/dev/null
sed -e 's#listen __LAN_IP__:18080 ssl;#listen 127.0.0.1:18080 ssl;#' -e 's#__PANEL_HOST__#panel.example.com#g' \
    -e '/listen \[::\]:18080/d' \
    -e "s#/tmp/#$RUN/tmp/#g" \
    -e "s#/certs/#$RUN/#g" \
    -e "s#root /usr/share/nginx/html;#root $ROOT/web/dist;#" \
    -e "s#include /etc/nginx/mime.types;#include $MIME;#" \
    -e "s#127.0.0.1:18081#127.0.0.1:$BACKEND_PORT#g" \
    "$ROOT/deploy/nginx.conf" > "$RUN/nginx.conf"
echo "differences from production config:"
diff "$ROOT/deploy/nginx.conf" "$RUN/nginx.conf" || :
exec nginx -c "$RUN/nginx.conf" -p "$RUN" -g 'daemon off;'
