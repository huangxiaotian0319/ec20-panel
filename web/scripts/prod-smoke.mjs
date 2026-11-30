// Read-only browser smoke test for a deployed EC20 panel (production safe).
//
// Hard guarantee: every non-GET request is blocked in the browser except POST /api/login and
// POST /api/logout, so this script cannot trigger repair, reboot, SMS, Bark or any save.
// It only navigates by URL and reads the DOM. It prints no credentials and no SMS content.
//
// Env: PANEL_AUTH_JSON  {"username": "...", "password": "..."}   (required)
//      PANEL_URL        e.g. https://panel.example.com:18080   (required)
//      PANEL_HOST_MAP   optional Chrome host-resolver-rules, e.g. "MAP panel.example.com 192.168.1.1"
//      PANEL_IGNORE_HTTPS_ERRORS=1  only for the local rehearsal with a self-signed certificate
//      SMOKE_OUT        screenshot directory, default ./screenshots-prod
import { chromium } from 'playwright-core'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'

if (!process.env.PANEL_URL) { console.log('FAIL PANEL_URL is required'); process.exit(2) }
const BASE = process.env.PANEL_URL.replace(/\/$/, '')
const ORIGIN = new URL(BASE).origin
const OUT = resolve(process.env.SMOKE_OUT || 'screenshots-prod')
const auth = JSON.parse(process.env.PANEL_AUTH_JSON || 'null')
if (!auth?.username || !auth?.password) { console.log('FAIL PANEL_AUTH_JSON is required'); process.exit(2) }
mkdirSync(OUT, { recursive: true })

const problems = []
const note = (ok, text) => { console.log((ok ? 'ok   ' : 'FAIL ') + text); if (!ok) problems.push(text) }
const ALLOWED_POSTS = new Set(['/api/login', '/api/logout'])
let blocked = 0

const browser = await chromium.launch({
  channel: 'chrome', headless: true,
  args: process.env.PANEL_HOST_MAP ? [`--host-resolver-rules=${process.env.PANEL_HOST_MAP}`] : []
})
const context = await browser.newContext({
  viewport: { width: 1440, height: 900 }, locale: 'zh-CN',
  ignoreHTTPSErrors: process.env.PANEL_IGNORE_HTTPS_ERRORS === '1'
})
await context.route('**/*', (route) => {
  const request = route.request()
  const url = new URL(request.url())
  if (url.origin !== ORIGIN && !['data:', 'blob:'].includes(url.protocol)) {
    problems.push('request to another origin: ' + url.origin)
    return route.abort()
  }
  if (request.method() !== 'GET' && !(request.method() === 'POST' && ALLOWED_POSTS.has(url.pathname))) {
    blocked++
    return route.abort()
  }
  return route.continue()
})
const page = await context.newPage()
page.on('pageerror', (e) => problems.push('page error: ' + e.message))
page.on('console', (m) => {
  if (m.type() !== 'error') return
  const text = m.text()
  if (text.startsWith('Failed to load resource') && !/content security policy/i.test(text)) return
  problems.push('console error: ' + text.slice(0, 200))
})
const failedResponses = []
page.on('response', (r) => {
  const path = new URL(r.url()).pathname
  if (r.status() >= 400 && !(path === '/api/login' && r.status() === 401)) failedResponses.push(r.status() + ' ' + path)
})

const shot = (name) => page.screenshot({ path: resolve(OUT, name + '.png') })
const visit = async (path) => { await page.goto(BASE + path, { waitUntil: 'networkidle' }); await page.waitForTimeout(800) }
const bodyHas = (text) => page.evaluate((t) => document.body.innerText.includes(t), text)
const api = (path) => page.evaluate(async (p) => {
  const r = await fetch('/api' + p, { credentials: 'same-origin' })
  return { status: r.status, body: r.ok ? await r.json() : null }
}, path)

try {
  await visit('/')
  note(page.url().includes('/login'), 'signed-out visit is redirected to the login page')
  await shot('login')
  await page.fill('input[placeholder="用户名"]', auth.username)
  await page.fill('input[placeholder="密码"]', auth.password)
  await page.click('button[type="submit"]')
  await page.waitForURL((u) => !u.pathname.startsWith('/login'), { timeout: 15000 })
  await page.waitForLoadState('networkidle')
  await page.waitForTimeout(1500)
  note(true, 'login through the page works')

  const diagnostics = await api('/diagnostics')
  note(diagnostics.status === 200, 'diagnostics API answers')
  const d = diagnostics.body || {}
  console.log(`     modem state=${d.state} registration=${d.registration} voice=${d.voice} sms=${d.sms} ready=${d.ready} sms_link=${d.sms_connected}`)
  console.log(`     host fresh=${d.host?.fresh} wwan_up=${d.host?.wwan_up} firewall_blocked=${d.host?.firewall_blocked} watchdog=${d.host?.watchdog_state}`)
  note(await bodyHas('功能状态') && await bodyHas('巡检可用率'), 'dashboard renders status tiles and availability')
  const pill = await page.evaluate(() => document.querySelector('header')?.innerText || '')
  console.log('     top bar: ' + pill.replace(/\s+/g, ' ').trim().slice(0, 60))
  // Hide SMS previews before taking the dashboard picture.
  await page.evaluate(() => {
    for (const el of document.querySelectorAll('h2,h3,div,span')) {
      if (el.childElementCount === 0 && el.textContent.trim() === '最近短信') {
        const card = el.closest('.ui-card')
        if (card) card.style.filter = 'blur(10px)'
      }
    }
  })
  await shot('dashboard')

  await visit('/device')
  const device = await api('/device')
  note(device.status === 200 && await bodyHas('Quectel'), 'device page renders the modem')
  if (device.body) {
    const s = device.body.signal || {}
    console.log(`     model=${device.body.model} signal rssi=${s.rssi} dbm=${s.dbm} level=${s.level} provider=${device.body.provider}`)
    note(!(await bodyHas(device.body.imei || '\u0000')), 'IMEI is masked by default')
    if (s.dbm != null) note(await bodyHas(`${s.dbm} dBm`), 'device page shows the signal reading from the API')
  }
  await shot('device')
  await page.locator('.el-tabs__item', { hasText: '蜂窝网络' }).click(); await page.waitForTimeout(2500)
  const network = await api('/network')
  note(network.status === 200 && await page.locator('[data-testid="network-card"]').count() === 1 && await bodyHas('网络选择'), 'network selection card renders')
  if (network.body?.available) console.log(`     operator mode=${network.body.mode} rat=${network.body.rat} roaming=${network.body.roaming} lte=${network.body.registration?.lte} cs=${network.body.registration?.cs} data=${network.body.data?.active} job=${network.body.job?.state || 'none'}`)
  await shot('network')
  await page.locator('.el-tabs__item', { hasText: '串口调试' }).click(); await page.waitForTimeout(600)
  note(await page.locator('[data-testid="at-console"]').count() === 1 && await page.locator('.at-entry').count() === 0, 'AT console renders (no command is sent)')

  await visit('/modems')
  const modems = await api('/modems')
  const configured = modems.body?.modems || []
  const labelled = await page.evaluate((labels) => labels.every((l) => document.body.innerText.includes(l)), configured.map((m) => m.label))
  note(modems.status === 200 && configured.length > 0 && labelled, `modems page lists all ${configured.length} configured modems`)
  for (const m of configured) console.log(`     ${m.id} usb=${m.usb} enabled=${m.enabled} default=${m.default} present=${m.present} ready=${m.live?.ready} problem=${m.problem ? 'yes' : 'no'}`)
  note(configured.filter((m) => m.enabled && m.plugged).every((m) => m.present && !m.problem), 'every plugged-in modem is reachable through its device nodes')
  console.log(`     plugged in but not configured: ${(modems.body?.detected || []).length}`)
  await shot('modems')

  await visit('/extensions')
  const extensions = await api('/extensions')
  const list = extensions.body?.extensions || []
  const shown = await page.evaluate((numbers) => numbers.every((n) => document.body.innerText.includes(n)), list.map((e) => e.number))
  note(extensions.status === 200 && list.length > 0 && shown, `extensions page lists all ${list.length} extensions`)
  console.log(`     online=${list.filter((e) => e.online).length} calls=${extensions.body?.calls?.length}`)
  await shot('extensions')

  await visit('/sms')
  const threads = await api('/sms/threads')
  const items = threads.body?.threads || []
  const first = items[0]?.number
  note(threads.status === 200 && (items.length === 0 || await bodyHas(first)), `SMS page lists conversations (${items.length} threads, ${threads.body?.total} messages; content not printed)`)
  await page.addStyleTag({ content: '.ui-card { filter: blur(14px) !important; }' })
  await shot('sms-blurred')

  await visit('/incidents')
  const incidents = await api('/incidents?limit=20')
  note(incidents.status === 200 && await bodyHas('事件日志'), `incident log renders (${incidents.body?.total} records)`)
  await shot('incidents')

  await visit('/settings')
  const system = await api('/system')
  note(system.status === 200 && await bodyHas('系统信息') && await bodyHas(system.body?.asterisk_version || '\u0000'), `settings page shows system info (panel ${system.body?.panel_version}, Asterisk ${system.body?.asterisk_version})`)
  await shot('settings')

  const availability = await api('/availability')
  console.log(`     availability ratio=${availability.body?.ratio} since=${availability.body?.since}`)

  const logout = await page.evaluate(async () => {
    const session = await (await fetch('/api/session', { credentials: 'same-origin' })).json()
    const r = await fetch('/api/logout', { method: 'POST', credentials: 'same-origin', body: '{}', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': session.csrf } })
    return r.status
  })
  note(logout === 200, 'logout revokes the session')
  note((await api('/diagnostics')).status === 401, 'API refuses the old session')
} catch (e) {
  problems.push('script error: ' + (e?.message || e))
} finally {
  await browser.close()
}
const unexpected = failedResponses.filter((x) => !x.startsWith('401 /api/diagnostics'))
if (unexpected.length) problems.push('failed responses: ' + [...new Set(unexpected)].join(', '))
console.log(`blocked non-GET requests: ${blocked} (expected 0)`)
if (blocked) problems.push('the page attempted a non-GET request')
for (const p of problems) console.log('FAIL ' + p)
console.log(problems.length ? '=== PROD SMOKE FAILED ===' : '=== PROD SMOKE PASSED ===')
process.exit(problems.length ? 1 : 0)
