#!/bin/sh
# First installation on an OpenWrt / iStoreOS router (BusyBox sh). Run from a staged copy of this
# repository that contains the built web UI as www/ (deploy/push.sh prepares and uploads it):
#   install.sh <staging dir>                 install, build the images, start everything
#   install.sh <staging dir> --prepare-only  only write the files under $EC20_BASE (no build, no start)
# Existing installations are never overwritten: use update.sh for those.
set -eu
BASE=${EC20_BASE:-/opt/asterisk-ec20-lan}
STAGE=${1:?usage: install.sh <staging dir> [--prepare-only]}
MODE=${2:-}
FILES='server.py panelapi.py sms.py diagnostics.py eventlog.py calls.py modem.py modems.py metrics.py esim.py'
say() { printf '%s\n' "$*"; }
die() { say "ABORT: $*"; exit 1; }

[ ! -e "$BASE/panel/server.py" ] || die "$BASE is already installed; use $BASE/update.sh <staging dir>"
[ -f "$STAGE/.env" ] || die "create $STAGE/.env from .env.example first"
. "$STAGE/.env"
for key in EC20_PUBLIC_HOST EC20_LAN_HOST EC20_LAN_CIDR; do
  eval "value=\${$key:-}"
  [ -n "$value" ] || die "$key is not set in .env"
done
[ -f "$STAGE/www/index.html" ] || die 'the web UI is not built; run deploy/push.sh on your computer'
for f in $FILES; do [ -f "$STAGE/backend/$f" ] || die "missing backend/$f"; done
if [ "$MODE" != '--prepare-only' ]; then
  docker compose version >/dev/null 2>&1 || die 'docker with the compose plugin is required'
  # Modems are found by the panel itself (USB vendor and product id); nothing has to be configured for them.
  ls /sys/bus/usb-serial/devices/ttyUSB* >/dev/null 2>&1 \
    || say 'NOTE: no USB serial port found. Plug in the modem (kmod-usb-serial-option); the panel picks it up by itself.'
fi

umask 077
for d in config data log panel panel-public/tls backups; do mkdir -p "$BASE/$d"; done
cp "$STAGE/.env" "$STAGE/compose.yaml" "$STAGE/Dockerfile" "$STAGE/Dockerfile.panel" "$BASE/"
cp "$STAGE"/config/*.conf "$BASE/config/"
for f in $FILES; do cp "$STAGE/backend/$f" "$BASE/panel/$f"; done
chmod 755 "$BASE/panel/sms.py"

# Secrets are generated here and never leave the router.
secret=$(head -c 512 /dev/urandom | tr -dc 'A-Za-z0-9' | cut -c1-32)
[ ${#secret} -eq 32 ] || die 'could not generate a secret'
sed "s/__AMI_SECRET__/$secret/" "$STAGE/config/manager.conf.template" > "$BASE/config/manager.conf"
printf '{"ami_user": "ec20-panel", "ami_secret": "%s", "bark_targets": []}\n' "$secret" > "$BASE/data/panel-sms-config.json"
sed -e "s#__LAN_IP__#$EC20_LAN_HOST#g" -e "s#__LAN_CIDR__#$EC20_LAN_CIDR#g" "$STAGE/config/pjsip-base.conf.template" > "$BASE/data/panel-pjsip-base.conf"

# Web UI behind nginx with TLS.
sed -e "s#__LAN_IP__#$EC20_LAN_HOST#g" -e "s#__PANEL_HOST__#$EC20_PUBLIC_HOST#g" "$STAGE/deploy/nginx.conf" > "$BASE/panel-public/nginx.conf"
cp "$STAGE/deploy/panel-public.compose.yaml" "$BASE/panel-public/compose.yaml"
rm -rf "$BASE/panel-public/www"
cp -r "$STAGE/www" "$BASE/panel-public/www"
chmod -R a+rX "$BASE/panel-public/www" "$BASE/panel-public/nginx.conf" "$BASE/panel-public/compose.yaml"
chmod 755 "$BASE" "$BASE/panel-public"
if [ ! -f "$BASE/panel-public/tls/fullchain.pem" ]; then
  # Self-signed for ten years; replace the two files with a real certificate when you have one
  # and set EC20_TLS_SELF_SIGNED= in .env.
  openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=$EC20_PUBLIC_HOST" \
    -addext "subjectAltName=DNS:$EC20_PUBLIC_HOST" \
    -keyout "$BASE/panel-public/tls/privkey.pem" -out "$BASE/panel-public/tls/fullchain.pem" 2>/dev/null \
    || die 'openssl could not create the certificate'
fi
chgrp -R 101 "$BASE/panel-public/tls"
chmod 750 "$BASE/panel-public/tls"
chmod 640 "$BASE"/panel-public/tls/*.pem

# Watchdog, update tools, verification.
cp "$STAGE/watchdog/watchdog.sh" "$STAGE/watchdog/watchdog-run.sh" "$BASE/"
cp "$STAGE/watchdog/notify.py" "$BASE/data/watchdog-notify.py"
cp "$STAGE/deploy/update.sh" "$STAGE/deploy/update-ui.sh" "$BASE/"
chmod 700 "$BASE/watchdog.sh" "$BASE/watchdog-run.sh" "$BASE/update.sh" "$BASE/update-ui.sh"
cp "$STAGE/deploy/verify.py" "$BASE/data/verify-panel.py"
chmod 644 "$BASE/data/verify-panel.py"
say "files written to $BASE"
[ "$MODE" != '--prepare-only' ] || exit 0

say 'building the Asterisk + chan_quectel image (several minutes the first time)'
docker build --network host -t local/asterisk-ec20:lan -f "$BASE/Dockerfile" "$BASE" > "$BASE/build.log" 2>&1 || die "image build failed, see $BASE/build.log"
docker compose -f "$BASE/compose.yaml" build >> "$BASE/build.log" 2>&1 || die "panel image build failed, see $BASE/build.log"

if [ "${EC20_KEEP_CELLULAR_DATA:-}" != 1 ]; then
  # The SIM is used for calls and SMS only: keep the modem's Internet interface down and rejected.
  if ! uci -q get firewall.ec20_block >/dev/null; then
    uci set firewall.ec20_block=zone
    uci set firewall.ec20_block.name=ec20_block
    # wwan+ = wwan0, wwan1, ...: every modem brings its own interface
    uci set firewall.ec20_block.device=wwan+
    uci set firewall.ec20_block.input=REJECT
    uci set firewall.ec20_block.output=REJECT
    uci set firewall.ec20_block.forward=REJECT
    uci commit firewall
    /etc/init.d/firewall reload >/dev/null 2>&1 || :
  fi
  cp "$STAGE/watchdog/99-ec20-no-internet" /etc/hotplug.d/net/99-ec20-no-internet
  for net in /sys/class/net/wwan*; do
    [ ! -e "$net" ] || ip link set dev "${net##*/}" down
  done
  say 'cellular Internet access of the modems is blocked (firewall zone ec20_block, wwan interfaces kept down)'
fi

docker compose -f "$BASE/compose.yaml" up -d --no-build
docker compose -f "$BASE/panel-public/compose.yaml" up -d
ok=0
for i in $(seq 1 40); do
  if curl -fsS -m 3 http://127.0.0.1:18081/api/session 2>/dev/null | grep -q '"authenticated": false'; then ok=1; break; fi
  sleep 2
done
[ "$ok" = 1 ] || die "the backend did not start; see: docker logs asterisk-ec20-lan"
line="* * * * * $BASE/watchdog-run.sh >/tmp/ec20-watchdog-last.log 2>&1 # ec20-watchdog"
if ! jobs=$(LC_ALL=C crontab -l 2>&1); then
  case "$jobs" in
    ''|*'no crontab for '*|*'No such file or directory'*) jobs= ;;
    *) die 'cannot read crontab' ;;
  esac
fi
if ! printf '%s\n' "$jobs" | grep -v '^[[:space:]]*#' | grep -qF "$BASE/watchdog-run.sh"; then
  { [ -z "$jobs" ] || printf '%s\n' "$jobs"; printf '%s\n' "$line"; } | crontab -
  crontab -l 2>/dev/null | grep -qxF "$line" || die 'watchdog cron entry was not installed'
  /etc/init.d/cron enable >/dev/null 2>&1 || :
  /etc/init.d/cron restart >/dev/null 2>&1 || :
fi
"$BASE/watchdog-run.sh" || :
docker exec asterisk-ec20-lan python3 /var/lib/asterisk/db/verify-panel.py || say 'WARNING: verification reported a problem (see above)'
say ''
say "Installed. Panel: https://$EC20_PUBLIC_HOST:18080  (the name must resolve to $EC20_LAN_HOST)"
say "Login: user and generated password are in $BASE/data/panel-auth.json; change the password in the panel."
say 'SIP extensions 1001 and 1002 were created; their passwords are shown in the panel (分机 → 连接参数).'
