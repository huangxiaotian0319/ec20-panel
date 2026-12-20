#!/bin/sh
# Update an installed gateway from a staged copy of this repository (BusyBox sh, runs on the router).
#   update.sh <staging dir>    backend + configuration; also the web UI when <staging dir>/www/index.html exists
#   update.sh --rollback       back to the backend (with its modem configuration and watchdog) that ran before the last update
# Staging dir: backend/ deploy/ compose.yaml Dockerfile.panel [www/ = built web UI (web/dist)]
# Nothing live is touched until the tests, the candidate image checks, the real-Asterisk self-test and the
# idle gate have passed. A backend that does not start, or under which a modem that was ready does not
# become ready again, is replaced by the previous one automatically.
set -eu
BASE=${EC20_BASE:-/opt/asterisk-ec20-lan}
PREV="$BASE/backups/panel-prev"
PREV_IMAGE=local/asterisk-ec20:panel-prev
CANDIDATE=local/asterisk-ec20:panel-candidate
FILES='server.py panelapi.py sms.py diagnostics.py eventlog.py calls.py modem.py modems.py metrics.py esim.py'
# Host files that belong to a version: restored together with the backend.
HOST='watchdog.sh watchdog-run.sh'
HOTPLUG=/etc/hotplug.d/net/99-ec20-no-internet
MODE=${1:-}
[ -n "$MODE" ] || { echo 'usage: update.sh <staging dir> | --rollback' >&2; exit 2; }

say() { printf '%s %s\n' "$(date '+%T')" "$*"; }
die() { say "ABORT: $*"; exit 1; }
cli() { docker exec asterisk-ec20-lan asterisk -rx "$1" 2>/dev/null; }
field() {
  printf '%s\n' "$2" | awk -F: -v k="$1" '
    {gsub(/^[ \t]+|[ \t]+$/, "", $1)}
    $1==k {n++; if(NF==2){gsub(/^[ \t]+|[ \t]+$/, "", $2); value=$2}}
    END{if(n==1) print value}'
}

wait_api() {  # $1 = attempts, 2 s apart
  i=0
  while [ "$i" -lt "$1" ]; do
    if curl -fsS -m 3 http://127.0.0.1:18081/api/session 2>/dev/null | grep -q '"authenticated": false'; then return 0; fi
    i=$((i + 1)); sleep 2
  done
  return 1
}

read_modems() {
  # A failed or partial CLI read is not a gateway with zero ready modems.
  table=$(cli 'quectel show devices') || return 1
  known=$(printf '%s\n' "$table" | awk '$1 ~ /^quectel[0-9]$/ {print $1}' | sort)
  [ -n "$known" ] && [ "$known" = "$expected" ] || return 1
  ready='' connected=''
  for d in $known; do
    state=$(cli "quectel show device state $d") || return 1
    [ "$(field Device "$state")" = "$d" ] || return 1
    status=$(field State "$state")
    case "$status" in Free|'Not connected'|'GSM not registered') ;; *) return 1;; esac
    if [ "$1" = idle ]; then
      for key in 'Calls/Channels' 'Tasks in queue' 'Commands in queue'; do
        [ "$(field "$key" "$state")" = 0 ] || return 1
      done
    fi
    case "$(field Voice "$state"):$(field SMS "$state")" in
      Yes:Yes)
        [ "$status" = 'Not connected' ] || connected="$connected $d"
        [ "$status" != Free ] || ready="$ready $d" ;;
      No:Yes|Yes:No|No:No) ;;
      *) return 1 ;;
    esac
  done
  return 0
}

wait_modems() {  # Even an unregistered modem must come back with its voice/SMS channel.
  i=0
  while [ "$i" -lt "$1" ]; do
    if read_modems check; then
      missing=''
      for d in $CONNECTED_BEFORE; do
        case "$connected " in *" $d "*) ;; *) missing="$missing $d";; esac
      done
      for d in $READY_BEFORE; do
        case "$ready " in *" $d "*) ;; *) missing="$missing $d";; esac
      done
      [ -n "$missing" ] || return 0
    else
      missing=' incomplete driver state'
    fi
    i=$((i + 5)); sleep 5
  done
  return 1
}

check_idle() {
  core=$(cli 'core show channels count') || die 'cannot read call state'
  [ "$(printf '%s\n' "$core" | awk '/^[0-9]+ active channels?$/{print $1}')" = 0 ] || die 'a call is active (or state unknown); retry later'
  read_modems idle || die 'modem busy, missing or state unknown; retry later'
  READY_BEFORE=$ready
  CONNECTED_BEFORE=$connected
}

idle_gate() {  # same rules as the watchdog: hold the shared lock, no call, no task on any modem
  exec 8>"$BASE/data/ec20-repair.lock"
  flock -n 8 || die 'monitor or repair is busy; retry in a minute'
  expected=quectel0
  if [ -e "$BASE/data/panel-modems.list" ] || [ -e "$BASE/data/panel-modems.json" ]; then
    ids=$(awk '$1 !~ /^quectel[0-9]$/ || seen[$1]++ || NF < 4 {exit 1} {print $1}' "$BASE/data/panel-modems.list") || die 'invalid modem list'
    expected=$(printf '%s\n' "$ids" | sort)
  fi
  check_idle
}

restore_prev() {  # every step is attempted; nonzero when any failed
  rc=0
  for f in $FILES; do
    if [ -f "$PREV/panel/$f" ]; then cp "$PREV/panel/$f" "$BASE/panel/$f" || rc=1; else rm -f "$BASE/panel/$f"; fi
  done
  for f in compose.yaml Dockerfile.panel config/modules.conf config/cdr.conf; do cp "$PREV/$f" "$BASE/$f" || rc=1; done
  if [ -f "$PREV/config/cdr_sqlite3_custom.conf" ]; then
    cp "$PREV/config/cdr_sqlite3_custom.conf" "$BASE/config/" || rc=1
  else
    rm -f "$BASE/config/cdr_sqlite3_custom.conf"
  fi
  # The modem configuration and the host watchdog go back with the backend they belong to.
  [ ! -f "$PREV/config/quectel.conf" ] || cp "$PREV/config/quectel.conf" "$BASE/config/quectel.conf" || rc=1
  for f in $HOST; do [ ! -f "$PREV/host/$f" ] || cp "$PREV/host/$f" "$BASE/$f" || rc=1; done
  [ ! -f "$PREV/host/watchdog-notify.py" ] || cp "$PREV/host/watchdog-notify.py" "$BASE/data/" || rc=1
  [ ! -f "$PREV/host/99-ec20-no-internet" ] || cp "$PREV/host/99-ec20-no-internet" "$HOTPLUG" || rc=1
  # A backend from before 2.3 has one outgoing line: its dialplan has no per-modem contexts.
  if ! grep -q 'modems' "$PREV/panel/server.py" 2>/dev/null; then
    sed -i '/^context=from-lan-quectel[0-9]$/d' "$BASE/config/pjsip.conf" || rc=1
  fi
  docker tag "$PREV_IMAGE" local/asterisk-ec20:panel || rc=1
  docker compose -f "$BASE/compose.yaml" up -d --no-build asterisk || rc=1
  wait_api 30 || rc=1
  return "$rc"
}

switch_to_candidate() {  # any failed step returns nonzero so the caller restores
  for f in $FILES; do cp "$STAGE/backend/$f" "$BASE/panel/$f" || return 1; done
  cp "$STAGE/compose.yaml" "$BASE/compose.yaml" || return 1
  cp "$STAGE/Dockerfile.panel" "$BASE/Dockerfile.panel" || return 1
  docker tag "$CANDIDATE" local/asterisk-ec20:panel || return 1
  docker compose -f "$BASE/compose.yaml" up -d --no-build asterisk || return 1
  wait_api 30
}

if [ "$MODE" = '--rollback' ]; then
  for f in compose.yaml Dockerfile.panel config/modules.conf config/cdr.conf panel/server.py panel/panelapi.py; do
    [ -f "$PREV/$f" ] || die "no rollback slot at $PREV"
  done
  docker image inspect "$PREV_IMAGE" >/dev/null 2>&1 || die "rollback image $PREV_IMAGE missing"
  idle_gate
  say 'restoring the previous backend, compose file and Asterisk module list'
  restore_prev || die 'the previous backend did not answer either; inspect the containers now'
  say 'previous backend API is answering'
  sleep 5
  wait_modems 180 || say 'WARNING: not every modem is back after 180 s (the watchdog keeps monitoring)'
  "$BASE/watchdog-run.sh" || :
  exec 8>&-
  say 'rollback complete (the web UI was not changed; pages of newer features will show errors)'
  exit 0
fi

STAGE=$MODE
[ -f "$BASE/panel/panelapi.py" ] || die "no installed gateway at $BASE (use deploy/install.sh for a new one)"
[ -f "$BASE/.env" ] || die "$BASE/.env is missing; create it from .env.example"
. "$BASE/.env"
[ -n "${EC20_PUBLIC_HOST:-}" ] && [ -n "${EC20_LAN_HOST:-}" ] || die "EC20_PUBLIC_HOST and EC20_LAN_HOST must be set in $BASE/.env"
for f in $FILES; do [ -f "$STAGE/backend/$f" ] || die "missing staged file backend/$f"; done
for f in backend/tests/test_panelapi.py backend/tests/test_features.py backend/tests/test_modems.py backend/tests/test_watchdog.py \
         backend/fixtures/fake_lpac.py backend/fixtures/fakeusb.py backend/fixtures/fake_docker.py deploy/verify.py deploy/selftest.sh deploy/update-ui.sh \
         watchdog/watchdog.sh watchdog/watchdog-run.sh watchdog/notify.py watchdog/99-ec20-no-internet compose.yaml Dockerfile.panel; do
  [ -f "$STAGE/$f" ] || die "missing staged file $f"
done
docker compose -f "$STAGE/compose.yaml" --env-file "$BASE/.env" config -q || die 'staged compose.yaml is not valid with this .env'
for f in $HOST; do sh -n "$STAGE/watchdog/$f" || die "watchdog/$f has a syntax error"; done
# The checks below run in containers without privileges: the staged sources must be readable by them.
chmod -R a+rX "$STAGE/backend" "$STAGE/watchdog" "$STAGE/deploy"
say 'staged files, .env and compose file checked'

say 'running backend and watchdog tests inside the production image'
docker run --rm --network none --cap-drop ALL --read-only --tmpfs /tmp:exec -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$STAGE/backend:/src:ro" -v "$STAGE/watchdog:/watchdog:ro" local/asterisk-ec20:panel sh -c \
  'for t in panelapi features modems diagnostics eventlog watchdog; do python3 /src/tests/test_$t.py || exit 1; done' \
  > "$BASE/panel-update-tests.log" 2>&1 || { tail -30 "$BASE/panel-update-tests.log"; die "tests failed in the production image, see $BASE/panel-update-tests.log"; }

say 'building the candidate image'
BUILD=$(mktemp -d)
mkdir "$BUILD/panel"
for f in $FILES; do cp "$STAGE/backend/$f" "$BUILD/panel/$f"; done
chmod 755 "$BUILD/panel/sms.py"
# lpac (eSIM) comes from the Alpine repository; this is the only step that needs Internet access.
printf 'FROM local/asterisk-ec20:panel\nRUN command -v lpac >/dev/null || apk add --no-cache lpac\nCOPY panel/ /opt/ec20-panel/\n' > "$BUILD/Dockerfile"
docker build --network host -t "$CANDIDATE" "$BUILD" > "$BASE/panel-update-build.log" 2>&1 \
  || { rm -rf "$BUILD"; die "image build failed, see $BASE/panel-update-build.log"; }
rm -rf "$BUILD"

say 'checking the candidate image'
docker run --rm --network none --cap-drop ALL --read-only --tmpfs /tmp -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$STAGE/backend:/tested:ro" "$CANDIDATE" sh -c '
  set -e
  cd /opt/ec20-panel
  test -x sms.py
  for f in '"$FILES"'; do cmp -s "$f" "/tested/$f"; done
  python3 -c "import sys; sys.path.insert(0, \"/opt/ec20-panel\"); import server, panelapi, calls, modem, modems, metrics, esim; assert server.panelapi is panelapi and esim.LPAC"
  lpac version | grep -q "\"code\":0"
' || die 'candidate image check failed'
# The backend reaches the modems through device nodes it creates itself. Rehearse that with the exact
# permissions of the compose file, on a USB serial number no device has: the open must get past the
# device rule (no such device), and a device outside the rule must stay closed.
docker run --rm --network none --cap-drop ALL --cap-add MKNOD --security-opt no-new-privileges --device-cgroup-rule 'c 188:* rwm' "$CANDIDATE" python3 -c '
import errno, os, stat
os.mkdir("/dev/ec20")
def attempt(major, minor):
    path = "/dev/ec20/t-%d-%d" % (major, minor)
    os.mknod(path, stat.S_IFCHR | 0o600, os.makedev(major, minor))
    try:
        os.close(os.open(path, os.O_RDWR | os.O_NONBLOCK | os.O_NOCTTY))
        return 0
    except OSError as error:
        return error.errno
assert attempt(188, 511) in (0, errno.ENXIO, errno.ENODEV), "USB serial ports are not reachable through device nodes"
assert attempt(10, 237) == errno.EPERM, "the device rule does not confine the container"
' || die 'this Docker cannot give the container access to USB serial ports by rule (device nodes + device_cgroup_rules); nothing was changed'
say 'running the self-test inside the candidate (real Asterisk: SMS hand-off, CDR, blacklist, two modems)'
docker run --rm --network none --cap-drop ALL --tmpfs /var/lib/asterisk/db -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$STAGE/deploy:/t:ro" "$CANDIDATE" sh /t/selftest.sh \
  || die 'self-test failed; the candidate would break calls or SMS'
say 'candidate verified: files identical, modules import, lpac runs, device access by rule works, self-test passed'

idle_gate
say 'idle gate passed; saving the rollback slot'
mkdir -p "$BASE/backups"
slot=$(mktemp -d "$PREV.XXXXXX")
mkdir "$slot/panel" "$slot/config" "$slot/host"
for f in $FILES; do [ ! -f "$BASE/panel/$f" ] || cp "$BASE/panel/$f" "$slot/panel/$f"; done
for f in compose.yaml Dockerfile.panel config/modules.conf config/cdr.conf config/quectel.conf; do cp "$BASE/$f" "$slot/$f"; done
[ ! -f "$BASE/config/cdr_sqlite3_custom.conf" ] || cp "$BASE/config/cdr_sqlite3_custom.conf" "$slot/config/"
for f in $HOST; do cp "$BASE/$f" "$slot/host/$f"; done
[ ! -f "$BASE/data/watchdog-notify.py" ] || cp "$BASE/data/watchdog-notify.py" "$slot/host/"
[ ! -f "$HOTPLUG" ] || cp "$HOTPLUG" "$slot/host/99-ec20-no-internet"
if [ -f "$STAGE/www/index.html" ]; then
  mkdir "$slot/www"
  cp -R "$BASE/panel-public/www/assets" "$slot/www/"
  for f in favicon.svg theme-init.js index.html; do
    [ ! -f "$BASE/panel-public/www/$f" ] || cp "$BASE/panel-public/www/$f" "$slot/www/"
  done
fi
if [ -d "$PREV" ]; then
  suffix=$(date +%Y%m%d-%H%M%S)-$$
  [ ! -e "$PREV-$suffix" ] || die 'previous backup already exists'
  docker tag "$PREV_IMAGE" "$PREV_IMAGE-$suffix"
  mv "$PREV" "$PREV-$suffix"
fi
mv "$slot" "$PREV"
docker tag local/asterisk-ec20:panel "$PREV_IMAGE"
check_idle
say "modems ready before the switch:${READY_BEFORE:- none}"

abort_restored() {  # $1 = what went wrong
  # Even if the HTTP API is down, Asterisk might have started taking calls.
  case "$(docker inspect -f '{{.State.Status}}' asterisk-ec20-lan 2>/dev/null)" in
    exited|dead|created) ;;
    *) (check_idle) || die "rollback deferred: activity or state unknown; inspect the gateway and retry $STAGE/deploy/update.sh --rollback when idle" ;;
  esac
  say "$1; restoring the previous backend"
  if restore_prev; then
    sleep 5
    wait_modems 180 || say 'WARNING: not every modem is back after 180 s (the watchdog keeps monitoring)'
    "$BASE/watchdog-run.sh" || :
    exec 8>&-
    die 'update aborted; previous backend restored and answering'
  fi
  exec 8>&-
  die 'update aborted and RESTORE FAILED: inspect the containers now'
}

say 'switching backend'
switch_to_candidate || abort_restored 'the new backend did not start or answer within 60 s'
say 'backend API is answering'
sleep 5
# Phone service must come back by itself: every modem that was ready before has to be ready again.
if wait_modems 150; then
  say "modems ready after the switch:${ready:- none}"
else
  abort_restored "not ready again within 150 s:$missing"
fi
# The host side of this version: watchdog (checks every modem) and the rule that keeps wwan interfaces down.
for f in $HOST; do cp "$STAGE/watchdog/$f" "$BASE/$f"; chmod 700 "$BASE/$f"; done
cp "$STAGE/watchdog/notify.py" "$BASE/data/watchdog-notify.py"
chmod 600 "$BASE/data/watchdog-notify.py"
[ ! -f "$HOTPLUG" ] || cp "$STAGE/watchdog/99-ec20-no-internet" "$HOTPLUG"
# Refresh host facts under the lock; only the scheduled watchdog should trigger recovery.
"$BASE/watchdog-run.sh" || :
exec 8>&-
for f in update.sh update-ui.sh; do cp "$STAGE/deploy/$f" "$BASE/$f"; chmod 700 "$BASE/$f"; done
if [ -f "$STAGE/www/index.html" ]; then
  say 'updating the web UI'
  sh "$BASE/update-ui.sh" "$STAGE" --keep-assets || die "web UI update failed; the backend is updated. Retry: $BASE/update-ui.sh $STAGE --keep-assets"
fi
cp "$STAGE/deploy/verify.py" "$BASE/data/verify-panel.py"
chmod 644 "$BASE/data/verify-panel.py"
docker exec asterisk-ec20-lan python3 /var/lib/asterisk/db/verify-panel.py \
  || die "verification failed; $BASE/update.sh --rollback restores the previous backend"
say 'update deployed'
