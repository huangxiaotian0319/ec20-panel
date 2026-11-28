#!/bin/sh
# Update an installed gateway from a staged copy of this repository (BusyBox sh, runs on the router).
#   update.sh <staging dir>    backend + configuration; also the web UI when <staging dir>/www/index.html exists
#   update.sh --rollback       back to the backend that ran before the last update
# Staging dir: backend/ deploy/ compose.yaml Dockerfile.panel [www/ = built web UI (web/dist)]
# Nothing live is touched until the tests, the candidate image checks, the real-Asterisk self-test and the
# idle gate have passed. A backend that does not start is replaced by the previous one automatically.
set -eu
BASE=${EC20_BASE:-/opt/asterisk-ec20-lan}
PREV="$BASE/backups/panel-prev"
PREV_IMAGE=local/asterisk-ec20:panel-prev
CANDIDATE=local/asterisk-ec20:panel-candidate
FILES='server.py panelapi.py sms.py diagnostics.py eventlog.py calls.py modem.py metrics.py esim.py'
MODE=${1:-}
[ -n "$MODE" ] || { echo 'usage: update.sh <staging dir> | --rollback' >&2; exit 2; }

say() { printf '%s %s\n' "$(date '+%T')" "$*"; }
die() { say "ABORT: $*"; exit 1; }
cli() { docker exec asterisk-ec20-lan asterisk -rx "$1" 2>/dev/null; }
field() { printf '%s\n' "$2" | awk -F: -v k="$1" '{gsub(/^[ \t]+|[ \t]+$/, "", $1); if($1==k){sub(/^[ \t]+/, "", $2); sub(/[ \t]+$/, "", $2); print $2; exit}}'; }

wait_api() {  # $1 = attempts, 2 s apart
  i=0
  while [ "$i" -lt "$1" ]; do
    if curl -fsS -m 3 http://127.0.0.1:18081/api/session 2>/dev/null | grep -q '"authenticated": false'; then return 0; fi
    i=$((i + 1)); sleep 2
  done
  return 1
}

wait_modem() {  # up to 180 s
  i=0
  while [ "$i" -lt 36 ]; do
    state=$(cli 'quectel show device state quectel0' || :)
    if [ "$(field State "$state")" = Free ] && [ "$(field Voice "$state")" = Yes ] && [ "$(field SMS "$state")" = Yes ]; then return 0; fi
    i=$((i + 1)); sleep 5
  done
  return 1
}

idle_gate() {  # same rules as the watchdog: hold the shared lock, no call, no modem task
  exec 8>"$BASE/data/ec20-repair.lock"
  flock -n 8 || die 'monitor or repair is busy; retry in a minute'
  core=$(cli 'core show channels count' || :)
  printf '%s\n' "$core" | grep -q '^0 active channels$' || die 'a call is active (or state unknown); retry later'
  state=$(cli 'quectel show device state quectel0' || :)
  for key in 'Calls/Channels' 'Tasks in queue' 'Commands in queue'; do
    [ "$(field "$key" "$state")" = 0 ] || die "modem busy or state unknown ($key); retry later"
  done
}

restore_prev() {  # every step is attempted; nonzero when any failed
  rc=0
  for f in $FILES; do
    if [ -f "$PREV/panel/$f" ]; then cp "$PREV/panel/$f" "$BASE/panel/$f" || rc=1; else rm -f "$BASE/panel/$f"; fi
  done
  for f in compose.yaml Dockerfile.panel config/modules.conf config/cdr.conf; do cp "$PREV/$f" "$BASE/$f" || rc=1; done
  [ -f "$PREV/config/cdr_sqlite3_custom.conf" ] || rm -f "$BASE/config/cdr_sqlite3_custom.conf"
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
  wait_modem || say 'WARNING: modem not ready after 180 s (the watchdog keeps monitoring)'
  exec 8>&-
  "$BASE/watchdog-run.sh" || :
  say 'rollback complete (the web UI was not changed; pages of newer features will show errors)'
  exit 0
fi

STAGE=$MODE
[ -f "$BASE/panel/panelapi.py" ] || die "no installed gateway at $BASE (use deploy/install.sh for a new one)"
[ -f "$BASE/.env" ] || die "$BASE/.env is missing; create it from .env.example"
. "$BASE/.env"
[ -n "${EC20_PUBLIC_HOST:-}" ] && [ -n "${EC20_LAN_HOST:-}" ] || die "EC20_PUBLIC_HOST and EC20_LAN_HOST must be set in $BASE/.env"
for f in $FILES; do [ -f "$STAGE/backend/$f" ] || die "missing staged file backend/$f"; done
for f in backend/tests/test_panelapi.py backend/tests/test_features.py backend/fixtures/fake_lpac.py deploy/verify.py deploy/selftest.sh deploy/update-ui.sh compose.yaml Dockerfile.panel; do
  [ -f "$STAGE/$f" ] || die "missing staged file $f"
done
for dev in "${EC20_AUDIO_TTY:-/dev/ttyUSB1}" "${EC20_DATA_TTY:-/dev/ttyUSB2}" "${EC20_SIDE_TTY:-/dev/ttyUSB3}"; do
  [ -c "$dev" ] || die "serial port $dev does not exist; the container could not start (check EC20_*_TTY in $BASE/.env)"
done
docker compose -f "$STAGE/compose.yaml" --env-file "$BASE/.env" config -q || die 'staged compose.yaml is not valid with this .env'
say 'staged files, .env, serial ports and compose file checked'

say 'running backend tests inside the production image'
docker run --rm --network none --cap-drop ALL --read-only --tmpfs /tmp -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$STAGE/backend:/src:ro" local/asterisk-ec20:panel sh -c \
  'python3 /src/tests/test_panelapi.py && python3 /src/tests/test_features.py && python3 /src/tests/test_diagnostics.py && python3 /src/tests/test_eventlog.py' \
  || die 'backend tests failed in the production image'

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
  python3 -c "import sys; sys.path.insert(0, \"/opt/ec20-panel\"); import server, panelapi, calls, modem, metrics, esim; assert server.panelapi is panelapi and esim.LPAC"
  lpac version | grep -q "\"code\":0"
' || die 'candidate image check failed'
say 'running the self-test inside the candidate (real Asterisk: SMS hand-off, CDR, blacklist dialplan)'
docker run --rm --network none --cap-drop ALL --tmpfs /var/lib/asterisk/db -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$STAGE/deploy:/t:ro" "$CANDIDATE" sh /t/selftest.sh \
  || die 'self-test failed; the candidate would break calls or SMS'
say 'candidate verified: files identical, modules import, lpac runs, self-test passed'

idle_gate
say 'idle gate passed; saving the rollback slot'
rm -rf "$PREV.new"
mkdir -p "$PREV.new/panel" "$PREV.new/config"
for f in $FILES; do [ ! -f "$BASE/panel/$f" ] || cp "$BASE/panel/$f" "$PREV.new/panel/$f"; done
for f in compose.yaml Dockerfile.panel config/modules.conf config/cdr.conf; do cp "$BASE/$f" "$PREV.new/$f"; done
[ ! -f "$BASE/config/cdr_sqlite3_custom.conf" ] || cp "$BASE/config/cdr_sqlite3_custom.conf" "$PREV.new/config/"
rm -rf "$PREV"
mv "$PREV.new" "$PREV"
docker tag local/asterisk-ec20:panel "$PREV_IMAGE"

say 'switching backend'
if ! switch_to_candidate; then
  say 'new backend did not start or answer within 60 s; restoring the previous one'
  if restore_prev; then
    exec 8>&-
    die 'update aborted; previous backend restored and answering'
  fi
  exec 8>&-
  die 'update aborted and RESTORE FAILED: inspect the containers now'
fi
say 'backend API is answering'
if wait_modem; then say 'modem channel is Free; voice and SMS ready'
else say 'WARNING: modem not ready after 180 s (the watchdog keeps monitoring)'; fi
exec 8>&-
"$BASE/watchdog-run.sh" || :
for f in update.sh update-ui.sh; do cp "$STAGE/deploy/$f" "$BASE/$f"; chmod 700 "$BASE/$f"; done
if [ -f "$STAGE/www/index.html" ]; then
  say 'updating the web UI'
  sh "$BASE/update-ui.sh" "$STAGE" || die "web UI update failed; the backend is updated. Retry: $BASE/update-ui.sh $STAGE"
fi
cp "$STAGE/deploy/verify.py" "$BASE/data/verify-panel.py"
chmod 644 "$BASE/data/verify-panel.py"
docker exec asterisk-ec20-lan python3 /var/lib/asterisk/db/verify-panel.py \
  || die "verification failed; $BASE/update.sh --rollback restores the previous backend"
say 'update deployed'
