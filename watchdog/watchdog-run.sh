#!/bin/sh
# Runs the watchdog, then writes what the panel shows about the host: cellular Internet block, cron,
# and the watchdog's last result for every modem.
set -u
umask 077
BASE=${EC20_WATCHDOG_BASE:-/opt/asterisk-ec20-lan}
RUN=${EC20_WATCHDOG_RUN:-/tmp/ec20-watchdog}
SYS=${EC20_WATCHDOG_SYS:-/sys}
"$BASE/watchdog.sh"
now=$(date +%s)
# Every modem brings its own Internet interface (wwan0, wwan1, ...): all of them must be down and rejected.
up=0
present=0
blocked=1
chains=''
for kind in input output forward; do
  nft list chain inet fw4 "${kind}_ec20_block" 2>/dev/null | grep -Eq 'jump reject_(from|to)_ec20_block' || blocked=0
  chains="$chains
$(nft list chain inet fw4 "$kind" 2>/dev/null | grep "jump ${kind}_ec20_block" | sed "s/^/$kind /")"
done
nft list chain inet fw4 reject_to_ec20_block 2>/dev/null | grep -q 'jump handle_reject' || blocked=0
nft list chain inet fw4 reject_from_ec20_block 2>/dev/null | grep -q 'jump handle_reject' || blocked=0
for net in "$SYS"/class/net/wwan*; do
  [ -e "$net/flags" ] || continue
  present=1
  flags=$(cat "$net/flags")
  [ "$((flags & 1))" = 0 ] || up=1
  for kind in input output forward; do
    # the rule names the interface itself, or a pattern that covers it (wwan*)
    printf '%s\n' "$chains" | grep "^$kind " | grep -Eq "\"(${net##*/}|wwan\*)\"" || blocked=0
  done
done
if [ "$present" = 0 ]; then
  # no modem interface right now: the block is judged by the rule for wwan0, as before
  for kind in input output forward; do
    printf '%s\n' "$chains" | grep "^$kind " | grep -Eq '"(wwan0|wwan\*)"' || blocked=0
  done
fi
cron=0
if crontab -l | grep -v '^[[:space:]]*#' | grep -qF 'watchdog-run.sh'; then
  pidof crond >/dev/null && cron=1
fi
enabled=1
[ ! -f "$BASE/watchdog.disabled" ] || enabled=0
result() {  # $1 = status file -> "stamp kind", limited to known words
  stamp=0
  kind=unknown
  if [ -f "$1" ]; then
    read -r stamp kind rest < "$1"
  fi
  case "$stamp" in ''|*[!0-9]*) stamp=0;; esac
  case "$kind" in healthy|unhealthy:|busy-or-unknown:|unknown:|recovery-requested:|container-stopped:|USB) :;; *) kind=unknown;; esac
}
# The summary fields describe the first modem (the only one before 2.3); "modems" has every modem.
modems=''
first=''
if [ -s "$BASE/data/panel-modems.list" ]; then
  for dev in $(awk '$1 ~ /^quectel[0-9]$/ && !seen[$1]++ {print $1}' "$BASE/data/panel-modems.list"); do
    if [ "$dev" = quectel0 ]; then result "$RUN/status"; else result "$RUN/$dev/status"; fi
    modems="$modems${modems:+,}\"$dev\":{\"state\":\"$kind\",\"checked_at\":$stamp}"
    [ -n "$first" ] || first="$stamp $kind"
  done
fi
if [ -n "$first" ]; then
  stamp=${first%% *}
  kind=${first#* }
elif [ -e "$BASE/data/panel-modems.list" ] || [ -e "$BASE/data/panel-modems.json" ]; then
  stamp=0
  kind=unknown
else
  result "$RUN/status"
fi
printf '{"checked_at":%s,"wwan_present":%s,"wwan_up":%s,"firewall_blocked":%s,"cron_enabled":%s,"enabled":%s,"watchdog_checked_at":%s,"watchdog_state":"%s","modems":{%s}}\n' \
  "$now" "$present" "$up" "$blocked" "$cron" "$enabled" "$stamp" "$kind" "$modems" > "$BASE/data/watchdog-host-health.json.new"
mv "$BASE/data/watchdog-host-health.json.new" "$BASE/data/watchdog-host-health.json"
