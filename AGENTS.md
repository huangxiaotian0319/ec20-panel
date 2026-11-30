# EC20 gateway panel

Web panel and telephony glue for an EC20 + Asterisk phone/SMS gateway on an OpenWrt router.
User-facing description, install and update: README.md. Installed under /opt/asterisk-ec20-lan.

## Layout
- `backend/` Python 3.12 stdlib only (runs inside the `asterisk-ec20-lan` container).
  - `panelapi.py` HTTP API (contract: `docs/API.md`); `server.py` startup, generated Asterisk config and dialplan.
  - `sms.py`, `diagnostics.py`, `eventlog.py`: live SMS/repair/journal code. Change them only when that is the task.
  - `calls.py` call log from CDR, call notifications, blacklist; `metrics.py` signal history; `esim.py` lpac wrapper.
  - `modem.py` everything on the spare AT port: read-only status queries, network selection and the data
    session (background jobs, one per modem, holding the repair lock), the AT console (`check()` decides
    what it sends; `REFUSED` lists what it never sends).
  - `modems.py` the modems the gateway manages: registry (`data/panel-modems.json`), USB discovery from sysfs,
    device nodes under `/dev/ec20`. Modem ids are `quectel0`…`quectel9`; everything per modem takes a
    `device` argument and defaults to the default modem, so a single-modem gateway behaves as before 2.3.
  - `dev_server.py` local API with fake hardware (`admin` / `ec20-dev-password`, port 18081): two EC20,
    the first configured, the second waiting to be added. Scenario file `backend/.devdata/scenario`
    (first modem): healthy | call | unregistered | offline.
- `web/` Vue 3 + Vite + TypeScript + Tailwind + Element Plus SPA (UI adapted from VoHive, see NOTICE.md).
- `config/` Asterisk config templates; `watchdog/` host-side watchdog; `deploy/` install, update, verify, self-test.
- `site/` (git-ignored) files copied from one live router: never commit, never put host names or addresses
  from it into tracked files.

## Rules learned the hard way
- Never send AT commands through chan_quectel (`quectel cmd`): a reply it cannot frame (AT+QTEMP) makes the
  driver time out and reconnect the modem (about 10 s without phone service). Use `modem.py` (spare AT port).
- Anything that touches the dialplan or Asterisk modules must pass `deploy/selftest.sh` (real Asterisk in a
  throwaway container); `deploy/update.sh` enforces it.
- The data switch (`modem.start_data`) only opens the modem's own data session. It must never bring a wwan
  interface up or touch the firewall: the router does not use cellular data.
- Anything that takes the modem off its network on purpose (scan, operator selection) goes through `modem._start`:
  it needs the modem idle (`Handler.quiet`) and holds `data/ec20-repair.lock` so the watchdog does not "recover" it.
  Such operations outlast nginx's 60 s proxy timeout, hence jobs polled through `GET /api/network`.
- Keep cellular data off (every wwan interface down, firewall block) and never bypass the watchdog's call/SMS
  activity checks. Recovery of one modem must not touch another: channel/modem stages need that modem idle,
  a container restart needs every modem idle.
- The first modem (`quectel0`) keeps the file names and notification ids it had before 2.3 (`watchdog-recoveries`,
  `/tmp/ec20-watchdog/status`, `sms_seen_<number>`); other modems get a `-<id>` suffix. Do not rename them.
- The watchdog is a host shell script (BusyBox ash on the router, dash in CI, bash locally): keep it POSIX and
  run `backend/tests/test_watchdog.py` after touching `watchdog/*.sh`.
- Never run `e2e.mjs` / `e2e-features.mjs` / `e2e-modems.mjs` against a router: they add extensions and modems,
  send SMS, reboot the modem.

## Checks
- Backend and watchdog: `for t in panelapi features modems diagnostics eventlog watchdog; do python3 backend/tests/test_$t.py || break; done`
- Web (in `web/`): `npm run typecheck && npm run lint && npm run test && npm run build`
- E2E (in `web/`, needs `python3 ../backend/dev_server.py --reset` and `npm run preview`):
  `node scripts/e2e.mjs`, then restart the dev server with `--reset` and `node scripts/e2e-features.mjs`,
  then `--reset` again and `node scripts/e2e-modems.mjs`; screenshots + DOM audit: `node scripts/screenshots.mjs`.
- Production (read-only): `web/scripts/prod-smoke.mjs` with `PANEL_URL`, `PANEL_AUTH_JSON`; on the router
  `docker exec asterisk-ec20-lan python3 /var/lib/asterisk/db/verify-panel.py`.

## Deploy
- `sh deploy/push.sh root@<router> update` builds the UI, uploads a staged copy and runs `deploy/update.sh`
  (tests in the production image, candidate image, self-test, idle gate, automatic restore, verify).
- Router side: `update.sh --rollback` (previous backend with its modem configuration and watchdog),
  `update-ui.sh <dir with www/>` (UI only, no restart).
- The telephony container reaches modems through device nodes it creates itself (`cap_add: MKNOD`,
  `device_cgroup_rules: c 188:* rwm` in compose.yaml); `update.sh` rehearses that before switching.
- Router-specific values live only in the router's `/opt/asterisk-ec20-lan/.env`.
