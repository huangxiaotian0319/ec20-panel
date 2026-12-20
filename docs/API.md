# EC20 Panel API v2

Source of truth: `backend/panelapi.py`. Base path `/api`. Same origin as the SPA (nginx serves the SPA and proxies `/api/`).

## Conventions

- JSON in, JSON out (`application/json; charset=utf-8`), except `/api/incidents.csv`.
- Errors: non-2xx with `{"error": "<Chinese message for the user>"}`. Show `error` as is.
  - `400` validation, `401` not logged in / session expired, `403` CSRF or origin rejected,
    `404` unknown, `409` repair refused (busy / cooldown), `429` login throttled or nginx rate limit
    (nginx 429 has an HTML body, no JSON), `503` backend/Asterisk not ready.
- All timestamps are Unix epoch **seconds** (float). Format in the browser's local timezone.
- Every response is `Cache-Control: no-store`.
- Auth: session cookie (HttpOnly, set by `/api/login`). The browser sends it automatically; use
  `credentials: 'same-origin'`.
- CSRF: every POST except `/api/login` needs header `X-CSRF-Token: <csrf>` where `csrf` comes from
  `/api/login` or `/api/session`. Keep it in memory only (never localStorage).
- Every POST needs `Content-Type: application/json` and a non-empty JSON object body (send `{}` when
  there are no fields). Body must be under 8 KB.
- POSTs are rejected (403) when `Origin`'s host:port differs from the page host, so in Vite dev the
  proxy must keep the original Host header (`changeOrigin: false`).
- Rate limits (nginx, per client IP): `/api/` 5 req/s with burst 30. Poll gently (see each endpoint)
  and pause polling while `document.hidden`.

On any `401` from an authenticated endpoint: drop local session state and go to the login page.

## Session

### GET /api/session  (no auth needed, never 401)
```json
{"authenticated": false, "version": "2.3.0"}
{"authenticated": true, "username": "admin", "csrf": "…", "version": "2.3.0"}
```

### POST /api/login
Request `{"username": "admin", "password": "…", "remember": false}`.
- `200` same shape as authenticated `/api/session`; sets the cookie. `remember: true` keeps the login
  for up to 30 days (7 days idle); otherwise it ends with the browser session (12 h idle, 7 days max).
- `400` missing fields, `401` `{"error": "用户名或密码不正确"}`.
- `429` `{"error": "尝试次数过多，请 10 分钟后再试", "retry_after": 598}` (+ `Retry-After` header).
  Five failures within 10 minutes lock that client for 10 minutes.

### POST /api/logout
`{}` → `{"ok": true}`; cookie cleared.

### POST /api/password
Request `{"current_password": "…", "new_password": "…", "confirm_password": "…"}`. New password 12–80
chars, no control characters. `200 {"ok": true}` and **every session is invalidated** (including the
caller's): go to the login page and ask the user to sign in with the new password. Username is fixed.

## Modems (2.3)

A gateway manages one or more modems. Each has an id (`quectel0` … `quectel9`), which is also its device
name in Asterisk, an optional name, and is bound to the USB port it is plugged into. The **default modem**
is the first enabled one in the list.

### The `device` parameter

- When present in a JSON body, `device` must be a nonempty string. `null`, `""` and lists are not omissions.
- **Live endpoints** take an optional `device=<id>` (query parameter for GET, body field for POST). Without
  it the default modem is meant, so a client that knows nothing about several modems keeps working.
  An unknown or disabled id is `400` `模组不存在或已停用`.
  `/api/diagnostics`, `/api/device`, `/api/raw`, `/api/cellular`, `/api/signal`, `/api/esim`,
  `POST /api/repair`, `/api/modem/reboot`, `/api/sms/send`, `/api/esim/*`.
- **History endpoints** take an optional `device` filter; without it they return the records of every
  modem. The filter may name a modem that was removed (its records are kept).
  `/api/sms/threads`, `/api/sms/messages`, `/api/sms/export.csv`, `POST /api/sms/delete` (conversation form), `/api/calls`,
  `/api/incidents`, `/api/incidents.csv`, `/api/availability`.
- Stored items carry `device` and `device_label` (the name, or the id when the modem is gone): SMS threads
  and messages, calls, incidents. An SMS conversation is a number **on one modem**: threads are keyed by
  `device` + `number`, and have `device_active` (false when that modem is disabled or removed, in which
  case nothing can be sent from the conversation).
- `/api/diagnostics` additionally returns `device`, `own_channels` (channels of this modem; equal to
  `active_channels` with a single modem; `safe_to_repair` is based on it) and reports the host watchdog's
  result for that modem in `host.watchdog_state` / `host.watchdog_checked_at`.
- `/api/extensions` additionally returns `lines` (`[{"id", "label", "default"}]`, the enabled modems) and
  per extension `line` (the modem it dials out through), `line_label`, `line_chosen` (false = it follows
  the default modem); mobile calls in `calls` have `device` / `device_label`.
  `POST /api/extensions/save` accepts `line`: a modem id, or `null` to follow the default modem; when the
  field is absent the stored choice is kept.

### GET /api/modems   (poll every 15 s)
```json
{
  "modems": [
    {"id": "quectel0", "name": "", "label": "模组 1", "usb": "1-4", "enabled": true, "default": true,
     "data": 2, "audio": 1, "side": 3, "ring": null,
     "plugged": true, "present": true, "ports": {"data": true, "audio": true, "side": true},
     "model": "Quectel EC20 / EC25", "usb_id": "2c7c:0125", "interfaces": [0, 1, 2, 3], "problem": null,
     "live": {"state": "Free", "registration": "Registered, home network", "registered": true,
              "provider": "CHINA MOBILE", "signal": {"rssi": 25, "dbm": -63, "level": 4},
              "voice": true, "sms": true, "model": "EC20F", "subscriber_number": null, "ready": true}}
  ],
  "detected": [
    {"usb": "1-5", "usb_id": "2c7c:0125", "model": "Quectel EC20 / EC25", "known": true, "product": "Android",
     "interfaces": [0, 1, 2, 3], "suggestion": {"data": 2, "audio": 1, "side": 3}}
  ],
  "limit": 8, "checked_at": 1795953000.1
}
```
- `data` / `audio` / `side`: USB interface numbers of the AT port the driver uses, the audio port and the
  spare AT port (`side` may be `null`). `ports` tells whether each is reachable right now.
- `ring`: `null` = an incoming call rings every extension; a list = only these; `[]` = hang up.
- `problem`: a Chinese sentence when the modem is enabled but cannot work (not plugged in, ports not
  reachable), else `null`. `live` is `null` for a disabled modem or when the driver does not answer.
- `detected`: USB devices with serial ports that are plugged in but not configured. `known: false` means
  the model is not in the table and the ports have to be chosen by the user (`suggestion` is all `null`).

### POST /api/modems/add
`{"usb": "1-5", "name": "副卡", "ring": ["1002"], "data": 2, "audio": 1, "side": 3}` — `usb` must be one of
`detected`; `name` (≤ 20 characters), `ring` and the ports are optional (ports default to `suggestion`).
`200` `{"ok": true, "id": "quectel1", …same as GET /api/modems}`. `400` validation or no free id (ids
referenced by stored records are reserved). `409` while any modem has a call, SMS or queued command,
the state is unknown, or the maintenance lock is held.

### POST /api/modems/update
`{"id": "quectel1", …}` with any of `name`, `ring`, `enabled` (bool), `default` (`true`: make it the default
modem), `usb` (rebind to a detected USB port), `data` / `audio` / `side`. Changing `enabled`, `usb`, `data`,
`audio` or `side` needs the gateway to be idle (`409` otherwise); name, ring list and default can change at any time.
The last enabled modem cannot be disabled.

### POST /api/modems/delete
`{"id": "quectel1"}` — removes it from the list (its SMS, calls and incidents stay). Needs the gateway to be
idle. The last enabled modem cannot be removed. Extensions assigned to a removed modem follow the
default; disabling a modem temporarily retains the original assignment.

## EC20 status

### GET /api/diagnostics   (poll every 10 s; server caches 5 s)
Health summary used for the dashboard and the health grid.
```json
{
  "state": "Free", "registration": "Registered, home network", "signal": "25, -63 dBm",
  "provider": "CHINA MOBILE", "model": "EC20F", "voice": true, "sms": true, "sim_identified": true,
  "active_channels": 0, "modem_calls": 0, "tasks": 0, "commands": 0, "registered_clients": 0,
  "sms_connected": true, "safe_to_repair": true, "ready": true, "usb_audio": true, "usb_control": true,
  "errors": [],
  "host": {"checked_at": 1795422181, "wwan_present": 1, "wwan_up": 0, "firewall_blocked": 1,
           "cron_enabled": 1, "enabled": 1, "watchdog_checked_at": 1795422180,
           "watchdog_state": "healthy", "fresh": true},
  "bark": {"sent": 4, "pending": 0, "failed": 0, "last_sent_at": 1794844801.67, "enabled": 2},
  "repair": {"id": "…", "state": "success", "message": "电话和短信通道已恢复就绪。…", "updated_at": 1794217924.73},
  "recoveries": [{"at": 1792995300, "action": "channel"}, {"at": 1794844740, "action": "modem"}],
  "checked_at": 1795422232.2
}
```
- `state`: chan_quectel device state. `Free` = idle and ready. Others seen: `Not connected`,
  `GSM not registered`, `Dialing`, `Ring`, `Active`, `Incoming`, `SMS`, `Unknown`.
- `ready` = `state == "Free" && voice && sms` (idle and ready; false during a call is normal).
- `registration` starts with `Registered` when on the network.
- `active_channels`, `modem_calls`, `tasks`, `commands`, `registered_clients` may be `null` (unknown).
- `safe_to_repair`: no call, no SMS task, state fully known. Repair/reboot buttons must be disabled
  when false or when `repair.state == "running"`.
- `errors`: Chinese strings to show next to the check time.
- `host`: written by the router's cron watchdog once a minute. `fresh` false = older than 150 s
  (treat host facts as unknown). `wwan_up` 0 and `firewall_blocked` 1 = cellular data is off and
  blocked (the intended state). `enabled` 0 = watchdog paused. May lack keys when never written.
- `bark`: watchdog status-notification counters; `enabled` = number of enabled Bark targets (or null).
- `repair.state`: `idle | running | success | failed | deferred | interrupted`; `message` is user text.
- `recoveries`: last 5 recovery actions; `action`: `channel` 通道重连, `modem` 模块重启, `container`
  服务重启, `manual` 面板修复.

Feature grid derived from this payload (same rules as the old panel; `registered` =
`registration.startsWith('Registered')`, `running` = `repair.state === 'running'`, tones ok/warn/bad):

| Tile | Value | Detail | Tone |
|---|---|---|---|
| 模块与 SIM | `usb_control && sim_identified` → 已识别; `usb_control` → SIM 待确认; else 设备未连接 | `model` or 检查模块供电与 USB | ok if both, else bad |
| 网络驻网 | registered → `已注册 · {provider}`; else 未注册 / 待确认 | `registration` | ok / bad |
| 信号强度 | `signal` | 来自 EC20 的信号读数 | ok if registered else warn |
| 电话通道 | `voice && registered` → (`modem_calls` ? 通话处理中 : 通道就绪); else 暂不可用 | `当前通话通道：{active_channels ?? 未知} · 分机已注册：{registered_clients ?? 未知}` | ok / warn |
| 短信收发 | `sms && registered && sms_connected` → 通道就绪; else 连接中 / 待检查 | `短信事件连接：{正常|未连接} · 排队任务：{tasks ?? 未知}` | ok / warn |
| Bark 推送 | `bark.enabled` → `{n} 个地址已启用`; else 未启用 / 待确认 | `状态通知：成功 {sent} · 待重试 {pending} · 失败 {failed}；最近接受：{time(last_sent_at) or 尚无记录}` | ok if enabled and no failed, else warn |
| 自动监控与恢复 | monitor → 已运行 · 每分钟检查; `host.fresh && !host.enabled` → 已暂停; else 未确认 / 状态过期 | `连续 3 次异常告警；恢复间隔 10 分钟，每小时最多 3 次。最近巡检：{time(host.watchdog_checked_at)}` | ok / warn |
| 蜂窝上网 | blocked → 已关闭并阻断; `host.fresh` → 需要检查; else 等待宿主机检查 | fresh → `接口：{开启|关闭} · 防火墙：{已阻断|未确认}`; else 宿主机状态超过 150 秒未更新 | ok / bad |
| 管理页面连接 | https → HTTPS 已连接; else HTTP 连接 | `location.host` | ok / warn |

`monitor = host.fresh && host.enabled && host.cron_enabled && (now - host.watchdog_checked_at < 150 || running)`;
`blocked = host.fresh && !host.wwan_up && host.firewall_blocked`.

### GET /api/device   (device page; poll every 10 s)
```json
{
  "name": "quectel0", "state": "Free", "manufacturer": "Quectel", "model": "EC20F",
  "firmware": "EC20CEFAGR08A03M4G", "imei": "860000000000001", "imsi": "460000000000001",
  "registration": "Registered, home network", "registered": true, "roaming": false,
  "signal": {"rssi": 25, "dbm": -63, "level": 4}, "provider": "CHINA MOBILE",
  "lac": "4E21", "cell_id": "2B3C40D", "subscriber_number": null, "smsc": "+8613800000000",
  "voice": true, "sms": true, "tasks": 0, "commands": 0,
  "calls": {"total": 0, "active": 0, "held": 0, "dialing": 0, "alerting": 0, "incoming": 0,
            "waiting": 0, "releasing": 0, "initializing": 0},
  "audio_port": "/dev/ttyUSB1", "data_port": "/dev/ttyUSB2", "checked_at": 1795422232.2
}
```
- String fields are `null` when the modem reports Unknown. Numbers may be `null`.
- `signal.level` 0–4 bars (0 = no/unknown signal); `rssi` 0–31; `dbm` negative integer.
- `imei`, `imsi`, `smsc` are sensitive: mask by default (e.g. `8600•••••••0001`), reveal on click.
- `503` when Asterisk is not answering.

### GET /api/raw?name=device|devices|endpoints|contacts|channels
`{"name": "device", "command": "quectel show device state quectel0", "output": "…text…", "checked_at": 1.0}`
Raw Asterisk CLI text for the "原始输出" tab (monospace `<pre>`). Contains IMEI/IMSI: load only when
the tab is opened, never poll in the background.

### POST /api/repair  and  POST /api/modem/reboot
Body `{}`. `202` returns the `repair` job object (`{id, state, message, updated_at}`); then keep
polling `/api/diagnostics` (every 3 s while `repair.state == "running"`) and show `repair.message`.
`409 {"error": "…"}` when refused (call/SMS in progress, watchdog busy, or cooldown: at least
10 minutes between recoveries and at most 3 per hour per modem). A reboot needs a spare AT port;
`409` if none is available. Other maintenance operations and in-flight SMS submissions hold the same lock.
- `/api/repair` = 检查并修复: no-op when healthy; otherwise channel reconnect, then modem reboot.
- `/api/modem/reboot` = 重启 EC20 模块: soft-reboots the modem even when healthy; phone and SMS are
  down for 1–2 minutes. Always confirm first with: `确定软重启 EC20 模块？电话和短信将暂时不可用。系统会先检查任务，蜂窝上网保持关闭。`

### GET /api/availability?days=14   (1–90; poll every 5 min)
```json
{
  "days": [
    {"date": "2026-11-20", "covered_seconds": 0, "downtime_seconds": 0, "incidents": 0, "ratio": null},
    {"date": "2026-11-22", "covered_seconds": 86400, "downtime_seconds": 3600, "incidents": 1, "ratio": 0.95833}
  ],
  "ratio": 0.94444, "covered_seconds": 194400, "downtime_seconds": 10800,
  "since": 1795212000, "checked_at": 1795406400
}
```
Share of time without a recorded incident, per Beijing-time calendar day, oldest first; the last
entry is today (partial). `ratio` null = no monitoring data for that day (before the journal began):
draw it gray. Top-level `ratio` null = no data at all. It is derived from the incident journal, so
label it "巡检可用率" and explain in a tooltip: 按异常日志统计；路由器关机或巡检停止期间没有记录。

### GET /api/system   (settings page; load once)
```json
{"panel_version": "2.2.0", "python_version": "3.12.15", "server_time": 1795422232.2,
 "asterisk_version": "20.15.2", "uptime_seconds": 1055795, "reload_seconds": 1055765,
 "sip": {"public_host": "gw.example.com", "lan_host": "192.168.1.1", "port": 5060,
         "transport": "UDP", "echo": "600", "rtp": "10000-10019"}}
```
`asterisk_version`, `uptime_seconds`, `reload_seconds` are null when Asterisk is not answering.

## SIP extensions

### GET /api/extensions   (poll every 15 s)
```json
{
  "extensions": [
    {"number": "1001", "name": "客厅话机", "state": "Not in use", "state_label": "在线 · 空闲",
     "online": true, "channels": 0,
     "contacts": [{"uri": "sip:1001@192.168.1.25:5060;ob", "address": "192.168.1.25:5060",
                   "status": "NonQual", "rtt_ms": null}]},
    {"number": "1003", "name": "书房", "state": "Unavailable", "state_label": "离线",
     "online": false, "channels": 0, "contacts": []}
  ],
  "calls": [
    {"channel": "PJSIP/1002-00000012", "kind": "sip", "extension": "1002", "context": "from-lan",
     "exten": "10086", "state": "Up", "state_label": "通话中", "application": "Dial",
     "data": "Quectel/quectel0/10086,60", "caller_id": "1002", "duration_seconds": 35,
     "bridge_id": "6f1c…", "unique_id": "1795400000.18"},
    {"channel": "Quectel/quectel0-0100000004", "kind": "mobile", "extension": null, "context": "incoming-mobile",
     "exten": "s", "state": "Up", "state_label": "通话中", "application": "AppDial",
     "data": "(Outgoing Line)", "caller_id": "10086", "duration_seconds": 35,
     "bridge_id": "6f1c…", "unique_id": "1795400000.19"}
  ],
  "sip": {"public_host": "gw.example.com", "lan_host": "192.168.1.1", "port": 5060,
          "transport": "UDP", "echo": "600", "rtp": "10000-10019"},
  "checked_at": 1795422232.2
}
```
- No passwords here. `online` = a SIP client is registered. `contacts[].status`: `Avail`, `Unavail`,
  `NonQual` (registered, not probed), `Unknown`; `rtt_ms` may be null. `address` may be cut short by
  Asterisk for long URIs; show it as informational text.
- `calls` = one entry per call leg (channel). `kind`: `sip` (an extension; `extension` set), `mobile`
  (the EC20 line), `other`. Legs of the same call share `bridge_id` (may be empty while ringing).
  `duration_seconds` may be null. Empty array when idle.
- `503` when Asterisk is not answering.

### GET /api/extensions/secret?number=1001
`{"number": "1001", "name": "客厅话机", "password": "…"}` or `404 {"error": "分机不存在"}`.
Fetch only when the user opens "连接参数"; do not cache or store. Connection parameters to show:
内网服务器 `sip.lan_host`, 外网服务器 `sip.public_host`（需 IPv6 网络）, 端口, 传输, 用户名 = 认证用户名 =
number, 密码, 回声测试 `sip.echo`.

### POST /api/extensions/save
`{"number": "1003", "name": "书房", "password": ""}` → `{"ok": true, "number": "1003", "created": true}`.
- `number`: 4–6 digits (cannot be changed when editing; it is the key).
- `name`: 1–40 chars of letters/digits/Chinese/underscore/space/dot/hyphen (`[\w .-]{1,40}`).
- `password`: empty = auto-generate (new) or keep the current one (existing). Otherwise 12–80 chars
  from `A-Za-z0-9_!@#%+=.,:-`.
- Applies immediately (Asterisk reloads; registered phones stay registered unless their password changed).

### POST /api/extensions/delete
`{"number": "1003"}` → `{"ok": true, "number": "1003", "created": false}`; `400` if it does not exist.
Confirm first (`删除分机 1003？`).

## SMS

### GET /api/sms/threads?limit=200   (poll every 10 s; `limit` 1–2000, default 200)
```json
{
  "threads": [
    {"number": "13800138000", "count": 3, "in_count": 2, "out_count": 1, "reply_to": "+8613800138000",
     "last": {"id": "…32 hex…", "direction": "in", "number": "+8613800138000", "body": "…",
              "created": 1795412590.78, "status": "received", "detail": "Bark 已推送 2/2 个地址",
              "bark_status": "sent"}}
  ],
  "thread_total": 212, "total": 148, "recent": {"in": 5, "out": 0},
  "health": {"connected": true, "bark_configured": true, "bark_count": 2}
}
```
- One thread per modem and contact, newest first. `device` and `number` form the conversation key
  (mainland numbers with and without `+86` are merged); `reply_to` is the number to send replies to.
- `recent` = messages in the last 24 h. `health.connected` false = SMS control link down (sending
  will be refused; say 短信控制连接中).
- `thread_total` = conversations stored; larger than `threads.length` when the list was cut by `limit`.
- Unread state is client-side: remember per-thread last seen `created` in localStorage; a thread is
  unread when its `last` is inbound and newer.

### GET /api/sms/messages?number=<thread number>&device=<id>&limit=50&before=<created>&before_cursor=<cursor>
`{"number": "13800138000", "messages": [ …oldest→newest… ], "has_more": true}`
Message = `{id, direction: "in"|"out", number, device, device_label, body, created, cursor, status, detail, bark_status}`.
`limit` 1–200. Returns the newest `limit` messages older than `before` (omit for the latest page).
For older pages send both `before` and `before_cursor` from the oldest loaded message so that equal
timestamps cannot skip messages. `cursor` is a positive integer tie-breaker, not a message id.
`before` alone still excludes the entire timestamp for older clients. While a thread is open,
refresh its latest page when the thread's `last.id` or `last.status` changes in the threads poll.
- `status` labels: `received` 已接收, `sending` 正在提交, `queued` 队列中, `submitted` 运营商已接受,
  `delivered` 已送达, `failed` 发送失败, `delivery_failed` 送达失败, `unknown` 结果待核对.
- `bark_status` (inbound only): `pending` 待推送, `sent` 已推送, `partial` 部分成功, `failed` 推送失败,
  `disabled` 未启用, `""` none.
- `detail`: Chinese explanation; show small under the bubble when non-empty.

### POST /api/sms/send
`{"number": "13800138000", "body": "…", "id": "<32 lowercase hex>"}` → `{"id": "…", "status": "submitted", "detail": "…"}`
- `number`: `+` optional, 3–20 digits, no spaces. `body`: 1–500 chars, no emoji (no code points above
  U+FFFF), no control chars except newline/tab.
- `id` is an idempotency key generated in the browser (16 random bytes as hex). Rules, to never
  double-send a paid SMS:
  - Reuse the same `id`, `device`, number and text after a network error or an invalid response.
    An identical retry returns the stored status and detail without another submission; changing the
    payload under the same id is `400`. This applies to new conversations as well as replies.
  - After a response: if `status` is `unknown` or `sending`, keep the `id` and the text; otherwise
    generate a new `id`, and clear the text unless `status` is `failed` or `delivery_failed`.
  - On request error show the error plus `；请先检查发送记录，避免重复发送`.
- Always confirm before sending: `确认使用 SIM 卡向 {number} 发送短信？长短信可能按多条计费。`
- May take up to ~10 s. `400` with a message when the SMS link is down or input is invalid.
  `409` while maintenance holds the gateway lock.

### POST /api/sms/delete
Two modes, exactly one per request; anything else → `400 {"error": "请求参数不正确"}`.
- By ids: `{"ids": ["<32 hex>", …]}` — 1–100 message ids. Unknown ids are ignored (idempotent).
- By thread: `{"number": "13800138000", "device": "quectel0", "through": 1795412590.78}` — include
  `device` to affect only this modem; omitting it matches all modems. `number` is the conversation key
  (1–64 chars); `through` is a unix timestamp (number, not bool, `0 < through < 1e11`). Deletes only
  messages with `created <= through`, so a message that arrived after the user last looked survives.
Response `200 {"deleted": n, "skipped": k}`: messages with status `sending` (send in flight) are never
deleted and are counted in `skipped`. Bark delivery/batch rows of deleted messages are removed too.
Confirm texts: single message `删除这条短信？删除后无法恢复。`; whole thread
`删除与 {number} 的全部 {count} 条短信？删除后无法恢复。`

### GET /api/sms/export.csv[?device=<id>]
All or filtered messages as CSV (UTF-8 with BOM, Beijing time): 时间, 方向, 号码, 内容, 状态, 说明, and
模组 on multi-modem installations. Cells that would be
read as spreadsheet formulas are prefixed with `'`. Use a plain `<a download>` link.

Messages returned by `/api/sms/messages` carry `code`: the verification code found in an inbound
message (4–8 digits next to 验证码 / code / OTP …) or `null`. Bark pushes for such messages set Bark's
`copy` field to the code.

Outbound status notes: `submitted` = the modem confirmed sending. If the network sends no delivery
report within 24 h the status stays `submitted` and `detail` says so; it is not a failure.

## Calls

Source: Asterisk CDR rows (cdr_sqlite3_custom → `/var/log/asterisk/master.db`); one item per call.

### GET /api/calls?limit=30&before=<cursor>&kind=all|missed|in|out   (poll every 15 s)
```json
{"enabled": true, "total": 12, "missed_week": 3, "has_more": true,
 "settings": {"notify_missed": true, "notify_incoming": false},
 "items": [{"id": "1795107190.12", "cursor": 17, "direction": "in", "number": "13901234567",
            "extension": "1001", "device": "quectel0", "status": "answered",
            "started": 1795107190.08, "duration": 185, "ring": 9}]}
```
- `direction` `in` (from the mobile network) or `out` (an extension dialled out through the modem).
- `status`: in → `answered` | `missed` | `blocked`; out → `answered` | `no_answer` | `busy` | `failed`
  (`failed` = the modem did not take the call).
- `duration` = talk seconds, `ring` = seconds before answer or hang-up. `number` may be empty (hidden caller).
- Next page: `before` = `cursor` of the last item. `limit` 1–200. `enabled` false = no CDR database yet.

### POST /api/calls/settings
`{"notify_missed": true}` and/or `{"notify_incoming": false}` → the new settings. Missed-call pushes go
out once a call ended unanswered; ring pushes when a call starts ringing. Both use the Bark targets.

### POST /api/calls/delete
`{"ids": ["<call id>", …]}` (1–100) → `{"deleted": n}`.

### GET /api/blacklist · POST /api/blacklist/add · POST /api/blacklist/delete
`{"numbers": [{"number": "13800138000", "added": 1795776790}]}`; add/delete take `{"number": "+8613800138000"}`
(`+` optional, 3–20 digits) and return the new list plus the stored key. Mainland mobile numbers are
stored in every form the network may present (with and without +86) and listed once. Calls from a
listed number are rejected by the dialplan before any extension rings.

## Cellular details and signal history

### GET /api/cellular[?fresh=1]
Read-only queries on the modem's spare AT port (never the port chan_quectel uses); cached 15 s.
`{"available": false, "reason": "…"}` when the port is not mapped into the container. Otherwise:
```json
{"available": true, "checked_at": 1795884792.5, "port": "/dev/ttyUSB3",
 "network": {"act": "FDD LTE", "plmn": "46000", "band": "LTE BAND 3", "channel": 1300},
 "operator": {"name": "CHINA MOBILE", "short": "CMCC"},
 "cell": {"state": "NOCONN", "rat": "LTE", "duplex": "FDD", "mcc": "460", "mnc": "00", "cell_id": "2B3C40D",
          "enb": 177092, "sector": 13, "pci": 110, "earfcn": 1300, "band": 3, "bandwidth_mhz": 20, "tac": "4E21"},
 "signal": {"rsrp": -98, "rsrq": -11, "rssi": -63, "sinr": 12},
 "sim": {"iccid": "8986…", "ready": true, "inserted": true}, "ims": {"enabled": true, "volte": true},
 "contexts": [{"cid": 1, "apn": "cmnet", "active": false}, {"cid": 5, "apn": "ims", "active": true}],
 "scan_mode": "自动", "temperature": 35, "firmware": "EC20CEFAGR08A03M4G", "errors": []}
```
`network` is null without service; `iccid` is sensitive (mask by default). `errors` lists queries that failed.
While a network job or lpac holds the port the last reading is returned with `"busy": true`.

### GET /api/signal?hours=24
One sample a minute is stored for 30 days; `hours` 1–720. Returns at most 240 averaged buckets:
`{"hours": 24, "since": …, "until": …, "bucket_seconds": 360, "latest": {…},
  "points": [{"t": 1795798392, "dbm": -66, "rsrp": -101, "rsrq": -12, "sinr": 6, "registered": true}]}`.
`dbm` is the driver's RSSI; `rsrp`/`rsrq`/`sinr` need the spare AT port. A bucket is `registered` only if
every sample in it was.

## Network selection, data session and AT console (2.4)

All of it goes through the spare AT port. The three POST routes of the network selection are refused with
`409` unless the modem is idle and that is known (no call, no SMS task, no queued command). They start one
background job per modem and answer `202` with the same object as `GET /api/network`; the job holds the
repair lock, so the watchdog and a manual repair wait for it.

### GET /api/network[?fresh=1]   (poll every 3 s while `job.state` is `running`)
`{"available": false, "reason": "…"}` without a spare AT port. Otherwise:
```json
{"available": true, "device": "quectel0", "checked_at": 1796055370.9,
 "mode": "auto", "operator": "CHINA MOBILE", "act": "4G", "rat": "auto", "roaming": "auto",
 "registration": {"lte": "home", "cs": "home"},
 "data": {"cid": 1, "apn": "cmnet", "active": false},
 "job": {"kind": "scan", "state": "done", "message": "扫描完成，找到 4 个网络", "started_at": …, "finished_at": …},
 "scan": {"scanned_at": …, "operators": [{"plmn": "46000", "name": "CHINA MOBILE", "status": "current", "act": 7, "rat": "4G"}]}}
```
- `mode`: `auto` | `manual` | `off` (deregistered) | `other`; `operator` is a name or, when selected by hand, the PLMN.
- `rat`: `auto` | `4g` | `3g` | `2g`; `roaming`: `auto` | `on` | `off`. A value the modem did not report is `null`.
- `registration.lte` / `.cs`: `home` | `roaming` | `searching` | `denied` | `idle` | `unknown` | `null`.
- `data`: the first context that is neither IMS nor SOS; `null` when it cannot be read (no SIM).
- `job`: the running or last job (`kind` `scan` | `select` | `data`, `state` `running` | `done` | `failed`), or `null`.
  `scan`: the last scan since the backend started, or `null`. `status`: `current` | `available` | `forbidden` | `unknown`.
- While a job runs the settings are the ones read before it; they are read again when it ends.

### POST /api/network/scan
`{}`. Runs `AT+COPS=?`: one to three minutes, during which the modem is off its network.
On an EC20 the main AT port does not answer either meanwhile: chan_quectel loses the modem and reconnects within
30 s after the scan (the same holds for `AT+COPS=…` of a selection).

### POST /api/network/select
Any of `{"operator": "auto" | "<PLMN>", "act": 0|2|7, "rat": "auto"|"4g"|"3g"|"2g", "roaming": "auto"|"on"|"off"}`
(`act` only with a PLMN: 0 2G, 2 3G, 7 4G). Written to the modem and kept across restarts. An operator the
modem cannot register on is not kept: the job fails and the modem is set back to automatic selection.
`{"operator": "auto", "rat": "auto", "roaming": "auto"}` removes every restriction.

### POST /api/network/data
`{"enabled": true|false}`. Opens or closes the modem's own data session (`AT+CGACT` on `data.cid`). The
router's wwan interface stays down and firewalled either way: nothing on the router or the LAN can use the
session. Not stored: after a restart the modem and the network decide again.

### POST /api/modem/at
`{"command": "AT+CSQ", "timeout": 10}` (`timeout` 1–45 s, default 10) →
`{"command": "AT+CSQ", "lines": ["+CSQ: 25,99", "OK"], "ok": true, "ms": 41}`; `ok` is false when the last
line is not `OK`. Nothing is logged or stored by the server.
- `400` for anything that is not one `AT+…` command (`AT`, `ATI`, `AT&V` are also accepted; no `;` chains), for the
  commands in `modem.REFUSED` (power off, firmware download, factory reset, IMEI and NV writes, SIM locks,
  `AT+CMGS`/`AT+CMGW`/`AT+CGDATA`), for writes of `AT+QCFG="usbnet"|"usbcfg"`, and for `AT+COPS` other than `AT+COPS?`
  (use the network selection).
- `409` when the modem is not idle (or that is unknown) and the command is not a plain query ending in `?`;
  `409` when the modem does not answer in time or the port is busy.

## eSIM (experimental)

lpac on the spare AT port. Reading (chip, profiles, notifications) has been seen working on one real removable
eUICC in an EC20; enabling, disabling, downloading and deleting are only tested against the simulator.

### GET /api/esim[?fresh=1]
`{"supported": false, "reason": "…"}` (no lpac or no spare port), or
`{"supported": true, "present": false, "message": "没有检测到 eUICC…"}` (ordinary SIM), or
```json
{"supported": true, "present": true, "eid": "8904…", "free_memory": 201666, "firmware": "4.6.0", "sgp22": "2.2.0",
 "profiles": [{"iccid": "8986…", "state": "enabled", "nickname": "主号", "provider": "China Mobile",
               "name": "CMCC eSIM", "cls": "operational"}],
 "notifications": [{"seq": 217, "operation": "enable", "address": "rsp.example.com", "iccid": "8986…"}]}
```
### POST /api/esim/profile · /api/esim/download · /api/esim/notifications
- profile: `{"action": "enable"|"disable"|"delete"|"nickname", "iccid": "…", "nickname": "…"}`
- download: `{"activation": "LPA:1$smdp.example.com$MATCHING-ID", "confirmation": "optional"}` (up to 3 min)
- notifications: `{"action": "process"|"remove", "seq": 217}`; without `seq` all of them. `process` sends
  the notification to the operator and removes it.
`409 {"error": "…"}` when the eUICC refuses, the modem has a call or a queued SMS/command, its state
is unknown or the gateway is performing maintenance.
Both eSIM routes also answer `409` while a network job or another exclusive maintenance task holds
the repair lock (lpac shares the port).
After enable/disable the modem must be restarted (`/api/modem/reboot`) to register with the new profile.

## Bark push targets

### GET /api/bark
`{"targets": [{"id": "…", "name": "iPhone", "url": "https://api.day.app/KEY", "enabled": true}], "limit": 10}`
`url` contains the device key: mask by default (password-style input with show/hide).

### POST /api/bark
`{"targets": [{"name": "iPhone", "url": "https://…", "enabled": true}]}` → same shape as GET (ids are
derived from the URL by the server). Whole-list replace; max `limit` targets; names ≤ 40 chars; URLs
unique, http/https, ≤ 512 chars, no spaces/userinfo/fragment. An empty list turns Bark off. Whole body
must stay under 8 KB.

### POST /api/sms/bark-test
`{}` (all enabled saved targets) or `{"id": "<target id>"}` →
`{"results": [{"id": "…", "name": "iPhone", "ok": true, "error": ""}], "sent": 1, "failed": 0}`.
Only saved + enabled targets can be tested; with unsaved edits ask the user to save first. `400` when
there is none.

## Incident journal

### GET /api/incidents?limit=20&offset=0&status=all&source=all   (poll every 30 s)
`status`: `all | open | recovered | failed | historical`. `source`: `all | automatic | manual | historical`.
```json
{
  "items": [{
    "id": "…", "source": "automatic", "status": "recovered", "status_label": "已恢复",
    "detected_at": 1794844021.42, "confirmed_at": 1794844141.55, "repair_started_at": 1794844143.64,
    "resolved_at": 1794844802.99, "last_seen_at": 1794844802.99,
    "reason_code": "registration_lost", "reason": "模块未注册语音网络；…", "checks": 10,
    "evidence": {"state": "GSM not registered", "registration": "Not registered, but searching",
                 "signal": "26, -61 dBm", "provider": "CHINA MOBILE", "voice": true, "sms": true,
                 "active_channels": 0, "modem_calls": 0, "tasks": 0, "commands": 0,
                 "usb_audio": true, "usb_control": true},
    "quality": "observed", "duration_seconds": 781.5, "repair_seconds": 659.3,
    "actions": [{"at": 1794844021.42, "source": "automatic", "action": "detected", "result": "observed",
                 "message": "…", "label": "发现异常"}]
  }],
  "total": 12, "limit": 20, "offset": 0,
  "counts": {"observing": 0, "confirmed": 0, "repairing": 0, "waiting": 0, "failed": 0,
             "recovered": 9, "transient": 2, "historical_unknown": 1},
  "checked_at": 1795422232.2
}
```
- Any of `detected_at`, `confirmed_at`, `repair_started_at`, `resolved_at`, `duration_seconds`,
  `repair_seconds` may be null → show 未记录 / 未知. `evidence` may be `{}`.
- `status` values and labels: observing 待确认, confirmed 异常已确认, repairing 等待修复结果, waiting 暂缓修复,
  failed 需要检查, recovered 已恢复, transient 短暂异常已恢复, historical_unknown 历史结果未知. Use
  `status_label`. Open (not yet recovered) = observing/confirmed/repairing/waiting/failed.
- `source`: automatic 自动巡检, manual 手动操作, historical 历史补录. `quality` other than `observed` =
  backfilled from old notifications.
- `counts` is global (ignores the filters); `total` respects them.
- Footnote to keep: 原因按检测到的症状记录，未证实的硬件或运营商根因不会推断。恢复时间为检测确认时间；历史补录使用已有通知时间，缺失项显示未记录。正常通话忙碌不会记为异常。

### GET /api/incidents.csv?status=all&source=all
CSV download (UTF-8 with BOM, `Content-Disposition: attachment`). Use a plain link
(`<a href="/api/incidents.csv?status=…&source=…" download>`); the cookie authenticates it.

## Local development

`python3 backend/dev_server.py` serves this API on `http://127.0.0.1:18081` with fake hardware and
seeded fictional data. Login `admin` / `ec20-dev-password`. Switch states by writing one word to
`backend/.devdata/scenario`: `healthy` (default), `call` (an active call), `unregistered` (modem off
the network; repair works and recovers after ~8 s), `offline` (Asterisk down: CLI-backed endpoints
return 503). In `healthy`, "重启 EC20 模块" takes ~20 s and then succeeds.
