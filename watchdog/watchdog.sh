#!/bin/sh
# Host-side watchdog. Never opens serial devices or enables cellular data.
# Checks every modem the panel manages: data/panel-modems.list (written by the panel backend) has one line
# per enabled modem, "<id> <usb port> <AT interface> <audio interface> <name>". Without that file (a panel
# backend older than 2.3) the single modem quectel0 on ttyUSB1/ttyUSB2 is checked, as it always was.
# Each modem has its own failure counter, alarm, recovery history and limits. Reconnecting or rebooting a
# modem only needs that modem to be idle; restarting the container needs every modem to be idle.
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
SYS=${EC20_WATCHDOG_SYS:-/sys}
DEVDIR=${EC20_WATCHDOG_DEV:-/dev}
mkdir -p "$RUN"
exec 9>"$RUN/lock"
flock -n 9 || exit 0
exec 8>"$BASE/data/ec20-repair.lock"
flock -n 8 || exit 0
[ ! -f "$BASE/watchdog.disabled" ] || exit 0
# Keep the modems' Internet interfaces disabled, including after USB re-enumeration.
for net in "$SYS"/class/net/wwan*; do
  [ ! -e "$net" ] || ip link set dev "${net##*/}" down
done
now=$(date +%s)
note() {
  printf '%s %s\n' "$(date '+%F %T')" "$*"
  logger -t ec20-watchdog "$*"
}
if [ -e "$BASE/data/panel-modems.list" ]; then
  list=$(cat "$BASE/data/panel-modems.list") || exit 0
  devices=$(printf '%s\n' "$list" | awk '$1 !~ /^quectel[0-9]$/ || seen[$1]++ || NF < 4 {exit 1} {print $1}') || exit 0
elif [ -e "$BASE/data/panel-modems.json" ]; then
  exit 0
else
  list='quectel0 legacy 2 1'
  devices=quectel0
fi
several=$(printf '%s\n' "$devices" | awk 'NF{n++} END{print (n>1) ? 1 : 0}')
select_modem() {
  # Everything about one modem: where it is plugged in, its state directory, how notifications name it.
  # The first modem keeps the files it always had, so a gateway with one modem behaves as before.
  dev=$1
  line=$(printf '%s\n' "$list" | awk -v d="$dev" '$1==d {print; exit}')
  usb=$(printf '%s\n' "$line" | awk '{print $2}')
  data_if=$(printf '%s\n' "$line" | awk '{print $3}')
  audio_if=$(printf '%s\n' "$line" | awk '{print $4}')
  name=$(printf '%s\n' "$line" | awk '{$1=$2=$3=$4=""; sub(/^ +/, ""); print}')
  case "$usb" in legacy|-) ;; ''|*[!0-9.-]*) usb=-;; esac
  case "$data_if" in ''|*[!0-9]*) data_if=-;; esac
  case "$audio_if" in ''|*[!0-9]*) audio_if=-;; esac
  if [ "$dev" = quectel0 ]; then
    run=$RUN; tag=''; history="$BASE/data/watchdog-recoveries"
  else
    run="$RUN/$dev"; tag="-$dev"; history="$BASE/data/watchdog-recoveries-$dev"
  fi
  mkdir -p "$run"
  who=''
  [ "$several" = 0 ] || who="（${name:-$dev}）"
}
status() {
  printf '%s %s\n' "$now" "$*" > "$run/status.new"
  mv "$run/status.new" "$run/status"
}
cli() { timeout 10 docker exec asterisk-ec20-lan asterisk -rx "$1" 2>/dev/null; }
field() {
  printf '%s\n' "${2-$state}" | awk -F: -v k="$1" '
    {gsub(/^[ \t]+|[ \t]+$/, "", $1)}
    $1==k {n++; if(NF==2){gsub(/^[ \t]+|[ \t]+$/, "", $2); value=$2}}
    END{if(n==1) print value}'
}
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
  # Journal entry for the modem being checked, written by the journal module of the panel image. The first
  # modem is the journal's default: nothing is added for it, so a journal from before 2.3 accepts the call.
  sub=$1
  shift
  [ "$dev" = quectel0 ] || set -- --device "$dev" "$@"
  if [ "$running" = true ]; then
    timeout 15 docker exec asterisk-ec20-lan python3 /opt/ec20-panel/eventlog.py "$sub" "$@" >/dev/null 2>&1 || :
  else
    timeout 20 docker run --rm --network none --cap-drop ALL --read-only --security-opt no-new-privileges -v "$BASE/data:/var/lib/asterisk/db" local/asterisk-ec20:panel python3 /opt/ec20-panel/eventlog.py "$sub" "$@" >/dev/null 2>&1 || :
  fi
}
port_present() {
  # Is the serial port of interface $1 of this modem there? Looks at sysfs only.
  if [ "$usb" = legacy ]; then [ -c "$DEVDIR/ttyUSB$1" ]; return; fi
  [ "$usb" != - ] && [ "$1" != - ] || return 1
  for port in "$SYS"/bus/usb/devices/"$usb":*."$1"/ttyUSB*; do
    [ ! -e "$port" ] || return 0
  done
  return 1
}
observe() {
  audio=0; control=0
  ! port_present "$audio_if" || audio=1
  ! port_present "$data_if" || control=1
  record observe "$1" "$2" "$device_state" "$(field 'GSM Registration Status')" "$(field RSSI)" "$(field 'Provider Name')" "$(field Voice)" "$(field SMS)" "$active" "$calls" "$tasks" "$commands" "$audio" "$control"
}
alarm() {
  if [ ! -f "$run/alarm" ]; then
    if notify enqueue "$now$tag-outage" "EC20 模块异常$who" "$1。将检查通话状态后尝试自动修复；蜂窝上网保持关闭。"; then
      printf '%s\n' "$now" > "$run/alarm"
    fi
  fi
}
failure() {
  n=$(cat "$run/failures" 2>/dev/null || printf 0)
  case "$n" in ''|*[!0-9]*) n=0;; esac
  n=$((n+1))
  printf '%s\n' "$n" > "$run/failures"
}
activity() {
  # active: channels in Asterisk as a whole ('' = unknown). mine: the ones that keep this modem from being
  # touched. With one modem that is every channel, as before; with several, only the channels of this modem.
  core=$(cli 'core show channels count') || core=''
  active=$(printf '%s\n' "$core" | awk '/^[0-9]+ active channels?$/{count++; n=$1} END{if(count==1) print n}')
  mine=$active
  if [ "$several" = 1 ] && [ -n "$active" ] && [ "$active" != 0 ]; then
    channels=$(cli 'core show channels concise') || channels=''
    # The list can fail or change between CLI reads. Do not turn partial/error output into "zero".
    mine=$(printf '%s\n' "$channels" | awk -F'!' -v p="Quectel/$dev-" -v total="$active" '
      NF < 14 || !$NF || $1 !~ /^[^\/[:space:]]+\/[^[:space:]]+$/ || seen[$1]++ {bad=1}
      $1 ~ /^Quectel\// && $1 !~ /^Quectel\/quectel[0-9]-.+$/ {bad=1}
      index($1,p)==1 {n++}
      END{if(!bad && NR==total) print n+0}')
  fi
}
idle_state() {
  case "$1" in Free|'Not connected'|'GSM not registered') return 0;; *) return 1;; esac
}
known_services() {
  case "$(field Voice "$1"):$(field SMS "$1")" in Yes:Yes|No:Yes|Yes:No|No:No) return 0;; *) return 1;; esac
}
idle_modem() {
  [ "$(field Device "$2")" = "$1" ] && idle_state "$(field State "$2")" && known_services "$2" &&
    [ "$(field 'Calls/Channels' "$2")" = 0 ] && [ "$(field 'Tasks in queue' "$2")" = 0 ] && [ "$(field 'Commands in queue' "$2")" = 0 ]
}
others_idle() {
  # Restarting the container interrupts every modem: none of them may have a call, an SMS or a command in progress.
  [ "$active" = 0 ] || return 1
  for other in $devices; do
    [ "$other" != "$dev" ] || continue
    text=$(cli "quectel show device state $other") || return 1
    idle_modem "$other" "$text" || return 1
  done
  return 0
}
check_modem() {
  state=$(cli "quectel show device state $dev") || state=''
  activity
  calls=$(field 'Calls/Channels')
  tasks=$(field 'Tasks in queue')
  commands=$(field 'Commands in queue')
  device_state=$(field 'State')
  [ "$(field Device)" = "$dev" ] && known_services "$state" || mine=''
  case "$device_state" in ''|Unknown) mine='';; esac
  # Fail closed: do not restart when activity cannot be determined.
  if ! idle_state "$device_state" || [ "$mine" != 0 ] || [ "$calls" != 0 ] || [ "$tasks" != 0 ] || [ "$commands" != 0 ]; then
    case "$mine:$calls:$tasks:$commands" in
      *[!0-9:]*|*::*|:*|*:)
        failure
        observe unknown "$n"
        [ "$n" -lt 3 ] || alarm '连续无法读取完整通道状态，为避免中断通话，自动重启已暂缓'
        status 'unknown: recovery deferred'
        return 0;;
    esac
    observe busy 0
    status 'busy-or-unknown: recovery deferred'
    printf '0\n' > "$run/failures"
    return 0
  fi
  if [ "$device_state" = Free ] && [ "$(field Voice)" = Yes ] && [ "$(field SMS)" = Yes ]; then
    if [ -f "$run/alarm" ]; then
      incident=$(cat "$run/alarm")
      if notify enqueue "$incident$tag-recovered" "EC20 已恢复$who" '模块已恢复空闲，电话和短信通道就绪；蜂窝上网仍关闭。'; then rm -f "$run/alarm"; fi
    fi
    observe healthy 0
    previous=$(cat "$run/health" 2>/dev/null || :)
    [ "$previous" = healthy ] || note "healthy: $dev free, voice and SMS ready"
    printf 'healthy\n' > "$run/health"
    printf '0\n' > "$run/failures"
    rm -f "$run/stage"
    status healthy
    return 0
  fi
  printf 'unhealthy\n' > "$run/health"
  failure
  observe unhealthy "$n"
  status "unhealthy: $device_state ($n checks)"
  [ "$n" -ge 3 ] || return 0
  alarm "连续检测到模块异常：$device_state"
  port_present "$audio_if" && port_present "$data_if" || { status 'USB missing: physical intervention required'; return 0; }
  mkdir -p "$BASE/data"
  touch "$history"
  recent=$(awk -v t="$now" '$1>t-3600 && $1<=t' "$history")
  count=$(printf '%s\n' "$recent" | awk 'NF{n++} END{print n+0}')
  last=$(tail -1 "$history" | awk '{print $1+0}')
  last=${last:-0}
  if [ "$count" -ge 3 ]; then
    if [ ! -f "$run/limited" ]; then
      notify enqueue "$now$tag-limited" "EC20 需要人工检查$who" '一小时内已尝试三次恢复，仍未恢复；暂停恢复操作，继续监测。' && touch "$run/limited"
    fi
    record action rate_limit failed '一小时内已尝试三次恢复，暂停修复并继续监测'
    status 'unhealthy: recovery rate limit'
    return 0
  fi
  rm -f "$run/limited"
  if [ "$((now-last))" -lt 600 ]; then record action cooldown waiting '修复操作至少间隔10分钟，继续监测'; status 'unhealthy: recovery cooldown'; return 0; fi
  # Recheck immediately before recovery to avoid acting on stale call state.
  state=$(cli "quectel show device state $dev") || state=''
  activity
  [ "$mine" = 0 ] && idle_modem "$dev" "$state" || { record action deferred waiting '修复前复查发现任务或状态不明，暂停操作'; status 'busy-or-unknown: recovery deferred'; return 0; }
  if [ "$(field State)" = Free ] && [ "$(field Voice)" = Yes ] && [ "$(field SMS)" = Yes ]; then
    status 'healthy'
    return 0
  fi
  stage=$(cat "$run/stage" 2>/dev/null || :)
  if [ "$stage" = channel ]; then
    action=modem
  elif [ "$stage" = modem ]; then
    action=container
  else
    action=channel
  fi
  if [ "$action" = container ] && [ "$several" = 1 ] && ! others_idle; then
    record action deferred waiting '重启电话服务会中断其他模组正在进行的通话或短信，暂停操作'
    status 'busy-or-unknown: recovery deferred'
    return 0
  fi
  record action "$action" requested "自动修复：$action；等待后续检查确认恢复"
  note "recovery requested: $action; $dev state=$device_state"
  printf '%s %s\n' "$now" "$action" >> "$history"
  printf '%s\n' "$action" > "$run/stage"
  tail -100 "$history" > "$history.new" && mv "$history.new" "$history"
  if [ "$action" = channel ]; then
    cli "quectel restart gracefully $dev"
  elif [ "$action" = modem ]; then
    if ! timeout 15 docker exec asterisk-ec20-lan python3 /opt/ec20-panel/modem.py reboot "$dev"; then
      record action deferred waiting '备用 AT 口不可用或未确认重启，等待下次检查'
      status 'unhealthy: modem reboot not confirmed'
      return 0
    fi
  else
    timeout 30 docker restart asterisk-ec20-lan
    restarted=1
  fi
  printf '0\n' > "$run/failures"
  status "recovery-requested: $action (not yet verified)"
}
running=$(timeout 8 docker inspect -f '{{.State.Running}}' asterisk-ec20-lan 2>/dev/null || :)
if [ -f "$BASE/data/watchdog-notifications.json" ]; then notify flush || :; fi
if [ "$running" != true ]; then
  # One alarm for the gateway, kept with the first modem; every modem shows the stopped service.
  select_modem "${devices%%[!a-z0-9]*}"
  who=''
  failure
  record observe service_down "$n"
  [ "$n" -lt 3 ] || alarm '电话短信容器未运行或无法查询，自动启动已停用以尊重手动停机，需要检查'
  for dev in $devices; do
    select_modem "$dev"
    status 'container-stopped: manual intervention required'
  done
  exit 0
fi
restarted=0
for dev in $devices; do
  # the container was just restarted for another modem: the rest is looked at next minute
  [ "$restarted" = 0 ] || break
  select_modem "$dev"
  check_modem
done
