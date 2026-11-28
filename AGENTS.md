# EC20 gateway panel

Web panel and telephony glue for an EC20 + Asterisk phone/SMS gateway on an OpenWrt router.
User-facing description, install and update: README.md. Installed under /opt/asterisk-ec20-lan.

## Layout
- `backend/` Python 3.12 stdlib only (runs inside the `asterisk-ec20-lan` container).
  - `panelapi.py` HTTP API (contract: `docs/API.md`); `server.py` startup, generated Asterisk config and dialplan.
  - `sms.py`, `diagnostics.py`, `eventlog.py`: live SMS/repair/journal code. Change them only when that is the task.
  - `calls.py` call log from CDR, call notifications, blacklist; `modem.py` read-only queries on the spare AT
    port; `metrics.py` signal history; `esim.py` lpac wrapper.
  - `dev_server.py` local API with fake hardware (`admin` / `ec20-dev-password`, port 18081).
    Scenario file `backend/.devdata/scenario`: healthy | call | unregistered | offline.
- `web/` Vue 3 + Vite + TypeScript + Tailwind + Element Plus SPA (UI adapted from VoHive, see NOTICE.md).
- `config/` Asterisk config templates; `watchdog/` host-side watchdog; `deploy/` install, update, verify, self-test.
- `site/` (git-ignored) files copied from one live router: never commit, never put host names or addresses
  from it into tracked files.

## Rules learned the hard way
- Never send AT commands through chan_quectel (`quectel cmd`): a reply it cannot frame (AT+QTEMP) makes the
  driver time out and reconnect the modem (about 10 s without phone service). Use `modem.py` (spare AT port).
- Anything that touches the dialplan or Asterisk modules must pass `deploy/selftest.sh` (real Asterisk in a
  throwaway container); `deploy/update.sh` enforces it.
- Keep cellular data off (wwan0 down, firewall block) and never bypass the watchdog's call/SMS activity checks.
- Never run `e2e.mjs` / `e2e-features.mjs` against a router: they add extensions, send SMS, reboot the modem.

## Checks
- Backend: `python3 backend/tests/test_panelapi.py && python3 backend/tests/test_features.py && python3 backend/tests/test_diagnostics.py && python3 backend/tests/test_eventlog.py`
- Web (in `web/`): `npm run typecheck && npm run lint && npm run test && npm run build`
- E2E (in `web/`, needs `python3 ../backend/dev_server.py --reset` and `npm run preview`):
  `node scripts/e2e.mjs`, then restart the dev server with `--reset` and `node scripts/e2e-features.mjs`;
  screenshots + DOM audit: `node scripts/screenshots.mjs`.
- Production (read-only): `web/scripts/prod-smoke.mjs` with `PANEL_URL`, `PANEL_AUTH_JSON`; on the router
  `docker exec asterisk-ec20-lan python3 /var/lib/asterisk/db/verify-panel.py`.

## Deploy
- `sh deploy/push.sh root@<router> update` builds the UI, uploads a staged copy and runs `deploy/update.sh`
  (tests in the production image, candidate image, self-test, idle gate, automatic restore, verify).
- Router side: `update.sh --rollback` (previous backend), `update-ui.sh <dir with www/>` (UI only, no restart).
- Router-specific values live only in the router's `/opt/asterisk-ec20-lan/.env`.
