#!/bin/sh
# Host-side watchdog. Never opens serial devices or enables cellular data.
set -u
umask 077
# This router has a timeout symlink but its BusyBox lacks the applet.
timeout() {
  limit=$1
  shift
  "$@" &
  child=$!
  (sleep "$limit"; kill -TERM "$child" 2>/dev/null) 8>&- 9>&- >/dev/null 2>&1 &
  timer=$!
  wait "$child"
  rc=$?
  kill "$timer" 2>/dev/null || :
  wait "$timer" 2>/dev/null || :
  return "$rc"
}
BASE=${EC20_WATCHDOG_BASE:-/opt/asterisk-ec20-lan}
RUN=${EC20_WATCHDOG_RUN:-/tmp/ec20-watchdog}
mkdir -p "$RUN"
exec 9>"$RUN/lock"
flock -n 9 || exit 0
exec 8>"$BASE/data/ec20-repair.lock"
flock -n 8 || exit 0
[ ! -f "$BASE/watchdog.disabled" ] || exit 0
# Keep the modem's Internet interface disabled, including after USB re-enumeration.
if [ -e /sys/class/net/wwan0 ]; then ip link set dev wwan0 down; fi
now=$(date +%s)
note() {
  printf '%s %s\n' "$(date '+%F %T')" "$*"
  logger -t ec20-watchdog "$*"
}
status() {
  printf '%s %s\n' "$now" "$*" > "$RUN/status.new"
  mv "$RUN/status.new" "$RUN/status"
}
cli() { timeout 10 docker exec asterisk-ec20-lan asterisk -rx "$1" 2>/dev/null; }
field() { printf '%s\n' "$state" | awk -F: -v k="$1" '{gsub(/^[ \t]+|[ \t]+$/, "", $1); if($1==k){sub(/^[ \t]+/, "", $2); sub(/[ \t]+$/, "", $2); print $2; exit}}'; }
notify() {
  if [ "$running" = true ]; then
    timeout 20 docker exec asterisk-ec20-lan python3 /var/lib/asterisk/db/watchdog-notify.py "$@"
  else
    timeout 25 docker run --rm --network host --cap-drop ALL --read-only --security-opt no-new-privileges \
      -v "$BASE/data:/var/lib/asterisk/db" local/asterisk-ec20:panel \
      python3 /var/lib/asterisk/db/watchdog-notify.py "$@"
  fi
}
record() {
  if [ "$running" = true ]; then
    timeout 15 docker exec asterisk-ec20-lan python3 /var/lib/asterisk/db/ec20-eventlog.py "$@" >/dev/null 2>&1 || :
  else
    timeout 20 docker run --rm --network none --cap-drop ALL --read-only --security-opt no-new-privileges -v "$BASE/data:/var/lib/asterisk/db" local/asterisk-ec20:panel python3 /var/lib/asterisk/db/ec20-eventlog.py "$@" >/dev/null 2>&1 || :
  fi
}
observe() {
  audio=0; control=0
  [ ! -c /dev/ttyUSB1 ] || audio=1
  [ ! -c /dev/ttyUSB2 ] || control=1
  record observe "$1" "$2" "$device_state" "$(field 'GSM Registration Status')" "$(field RSSI)" "$(field 'Provider Name')" "$(field Voice)" "$(field SMS)" "$active" "$calls" "$tasks" "$commands" "$audio" "$control"
}
alarm() {
  if [ ! -f "$RUN/alarm" ]; then
    if notify enqueue "$now-outage" 'EC20 模块异常' "$1。将检查通话状态后尝试自动修复；蜂窝上网保持关闭。"; then
      printf '%s\n' "$now" > "$RUN/alarm"
    fi
  fi
}
failure() {
  n=$(cat "$RUN/failures" 2>/dev/null || printf 0)
  case "$n" in ''|*[!0-9]*) n=0;; esac
  n=$((n+1))
  printf '%s\n' "$n" > "$RUN/failures"
}
running=$(timeout 8 docker inspect -f '{{.State.Running}}' asterisk-ec20-lan 2>/dev/null || :)
if [ -f "$BASE/data/watchdog-notifications.json" ]; then notify flush || :; fi
if [ "$running" != true ]; then
  failure
  record observe service_down "$n"
  [ "$n" -lt 3 ] || alarm '电话短信容器未运行或无法查询，自动启动已停用以尊重手动停机，需要检查'
  status 'container-stopped: manual intervention required'
  exit 0
fi
state=$(cli 'quectel show device state quectel0' || :)
core=$(cli 'core show channels count' || :)
calls=$(field 'Calls/Channels')
tasks=$(field 'Tasks in queue')
commands=$(field 'Commands in queue')
device_state=$(field 'State')
active=$(printf '%s\n' "$core" | awk '/^[0-9]+ active channels$/{print $1; exit}')
# Fail closed: do not restart when activity cannot be determined.
if [ "$active" != 0 ] || [ "$calls" != 0 ] || [ "$tasks" != 0 ] || [ "$commands" != 0 ]; then
  case "$active:$calls:$tasks:$commands" in
    *[!0-9:]*|*::*|:*|*:)
      failure
      observe unknown "$n"
      [ "$n" -lt 3 ] || alarm '连续无法读取完整通道状态，为避免中断通话，自动重启已暂缓'
      status 'unknown: recovery deferred'
      exit 0;;
  esac
  observe busy 0
  status 'busy-or-unknown: recovery deferred'
  printf '0\n' > "$RUN/failures"
  exit 0
fi
if [ "$device_state" = Free ] && [ "$(field Voice)" = Yes ] && [ "$(field SMS)" = Yes ]; then
  if [ -f "$RUN/alarm" ]; then
    incident=$(cat "$RUN/alarm")
    if notify enqueue "$incident-recovered" 'EC20 已恢复' '模块已恢复空闲，电话和短信通道就绪；蜂窝上网仍关闭。'; then rm -f "$RUN/alarm"; fi
  fi
  observe healthy 0
  previous=$(cat "$RUN/health" 2>/dev/null || :)
  [ "$previous" = healthy ] || note 'healthy: EC20 free, voice and SMS ready'
  printf 'healthy\n' > "$RUN/health"
  printf '0\n' > "$RUN/failures"
  rm -f "$RUN/stage"
  status healthy
  exit 0
fi
printf 'unhealthy\n' > "$RUN/health"
failure
observe unhealthy "$n"
status "unhealthy: $device_state ($n checks)"
[ "$n" -ge 3 ] || exit 0
alarm "连续检测到模块异常：$device_state"
[ -c /dev/ttyUSB1 ] && [ -c /dev/ttyUSB2 ] || { status 'USB missing: physical intervention required'; exit 0; }
history="$BASE/data/watchdog-recoveries"
mkdir -p "$BASE/data"
touch "$history"
recent=$(awk -v t="$now" '$1>t-3600 && $1<=t' "$history")
count=$(printf '%s\n' "$recent" | awk 'NF{n++} END{print n+0}')
last=$(tail -1 "$history" | awk '{print $1+0}')
last=${last:-0}
if [ "$count" -ge 3 ]; then
  if [ ! -f "$RUN/limited" ]; then
    notify enqueue "$now-limited" 'EC20 需要人工检查' '一小时内已尝试三次恢复，仍未恢复；暂停恢复操作，继续监测。' && touch "$RUN/limited"
  fi
  record action rate_limit failed '一小时内已尝试三次恢复，暂停修复并继续监测'
  status 'unhealthy: recovery rate limit'
  exit 0
fi
rm -f "$RUN/limited"
if [ "$((now-last))" -lt 600 ]; then record action cooldown waiting '修复操作至少间隔10分钟，继续监测'; status 'unhealthy: recovery cooldown'; exit 0; fi
# Recheck immediately before recovery to avoid acting on stale call state.
state=$(cli 'quectel show device state quectel0' || :)
core=$(cli 'core show channels count' || :)
active=$(printf '%s\n' "$core" | awk '/^[0-9]+ active channels$/{print $1; exit}')
[ "$active" = 0 ] && [ "$(field 'Calls/Channels')" = 0 ] && [ "$(field 'Tasks in queue')" = 0 ] && [ "$(field 'Commands in queue')" = 0 ] || { record action deferred waiting '修复前复查发现任务或状态不明，暂停操作'; status 'busy-or-unknown: recovery deferred'; exit 0; }
stage=$(cat "$RUN/stage" 2>/dev/null || :)
if [ "$stage" = channel ]; then
  action=modem
elif [ "$stage" = modem ]; then
  action=container
else
  action=channel
fi
record action "$action" requested "自动修复：$action；等待后续检查确认恢复"
note "recovery requested: $action; state=$device_state"
printf '%s %s\n' "$now" "$action" >> "$history"
printf '%s\n' "$action" > "$RUN/stage"
tail -100 "$history" > "$history.new" && mv "$history.new" "$history"
if [ "$action" = channel ]; then
  cli 'quectel restart gracefully quectel0'
elif [ "$action" = modem ]; then
  cli 'quectel cmd quectel0 AT+CFUN=1,1'
else
  timeout 30 docker restart asterisk-ec20-lan
fi
printf '0\n' > "$RUN/failures"
status "recovery-requested: $action (not yet verified)"
