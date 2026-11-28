#!/bin/sh
set -u
umask 077
BASE=/opt/asterisk-ec20-lan
"$BASE/watchdog.sh"
now=$(date +%s)
up=0
present=0
if [ -e /sys/class/net/wwan0/flags ]; then
  present=1
  flags=$(cat /sys/class/net/wwan0/flags)
  up=$((flags & 1))
fi
blocked=1
for kind in input output forward; do
  nft list chain inet fw4 "${kind}_ec20_block" 2>/dev/null | grep -Eq 'jump reject_(from|to)_ec20_block' || blocked=0
  nft list chain inet fw4 "$kind" 2>/dev/null | grep -q "wwan0.*jump ${kind}_ec20_block" || blocked=0
done
nft list chain inet fw4 reject_to_ec20_block 2>/dev/null | grep -q 'jump handle_reject' || blocked=0
nft list chain inet fw4 reject_from_ec20_block 2>/dev/null | grep -q 'jump handle_reject' || blocked=0
cron=0
if crontab -l | grep -q '^[^#].*watchdog-run.sh'; then
  pidof crond >/dev/null && cron=1
fi
enabled=1
[ ! -f "$BASE/watchdog.disabled" ] || enabled=0
stamp=0
kind=unknown
if [ -f /tmp/ec20-watchdog/status ]; then
  read -r stamp kind rest < /tmp/ec20-watchdog/status
fi
case "$stamp" in ''|*[!0-9]*) stamp=0;; esac
case "$kind" in healthy|unhealthy:|busy-or-unknown:|unknown:|recovery-requested:|container-stopped:|USB) :;; *) kind=unknown;; esac
printf '{"checked_at":%s,"wwan_present":%s,"wwan_up":%s,"firewall_blocked":%s,"cron_enabled":%s,"enabled":%s,"watchdog_checked_at":%s,"watchdog_state":"%s"}\n' \
  "$now" "$present" "$up" "$blocked" "$cron" "$enabled" "$stamp" "$kind" > "$BASE/data/watchdog-host-health.json.new"
mv "$BASE/data/watchdog-host-health.json.new" "$BASE/data/watchdog-host-health.json"
