// E2E for several modems against the dev server (fake hardware: two EC20 on USB ports 1-4 and 1-5).
// Starts from a freshly reset dev server, where the first modem is configured and the second one waits
// to be added. Also writes screenshots/modems-*.png. Never run against a real router: it changes settings.
// Env: E2E_BASE_URL (default http://127.0.0.1:4173), E2E_HOST_MAP (host-resolver-rules),
//      E2E_IGNORE_HTTPS_ERRORS=1, EC20_DEV_DATA (default ../backend/.devdata)
import { chromium } from 'playwright-core'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { execSync } from 'node:child_process'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const BASE = process.env.E2E_BASE_URL || 'http://127.0.0.1:4173'
const HOST_MAP = process.env.E2E_HOST_MAP || ''
const IGNORE_HTTPS = process.env.E2E_IGNORE_HTTPS_ERRORS === '1'
const DEV_DATA = process.env.EC20_DEV_DATA || resolve(here, '../../backend/.devdata')
const OUT = resolve(here, '../screenshots')
mkdirSync(OUT, { recursive: true })
writeFileSync(resolve(DEV_DATA, 'scenario'), 'healthy\n')
const sleep = (ms) => new Promise(r => setTimeout(r, ms))
let failures = 0
const step = (n) => console.log(`STEP ${n}`)
const assert = (ok, msg) => { if (ok) console.log(`  ok: ${msg}`); else { failures++; console.log(`FAIL ${msg}`) } }
const file = (name) => readFileSync(resolve(DEV_DATA, name), 'utf8')
const sql = (db, q) => execSync(`sqlite3 "${resolve(DEV_DATA, db)}" "${q}"`).toString().trim()

const browser = await chromium.launch({ channel: 'chrome', headless: true, args: HOST_MAP ? [`--host-resolver-rules=${HOST_MAP}`] : [] })
async function open(width, height, scheme, extra = {}) {
  const ctx = await browser.newContext({ viewport: { width, height }, colorScheme: scheme, acceptDownloads: true, ignoreHTTPSErrors: IGNORE_HTTPS, ...extra })
  await ctx.addInitScript((s) => { try { localStorage.setItem('theme', s) } catch { /* ignore */ } }, scheme)
  const page = await ctx.newPage()
  page.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) { failures++; console.log('FAIL console error: ' + m.text().slice(0, 200)) } })
  page.on('pageerror', (e) => { failures++; console.log('FAIL page error: ' + String(e).slice(0, 200)) })
  await page.goto(BASE + '/login', { waitUntil: 'networkidle' })
  await page.fill('input[placeholder="用户名"]', 'admin')
  await page.fill('input[placeholder="密码"]', 'ec20-dev-password')
  await page.click('button[type="submit"]')
  await page.waitForURL((u) => !u.pathname.startsWith('/login'), { timeout: 10000 })
  return { ctx, page }
}
const shot = async (page, name) => { await page.screenshot({ path: resolve(OUT, `modems-${name}.png`) }); console.log(`  shot modems-${name}.png`) }
const confirm = async (page, label) => { await page.locator('.el-message-box button', { hasText: label }).click(); await sleep(1000) }
const go = async (page, path) => { await page.goto(BASE + path, { waitUntil: 'networkidle' }); await sleep(700) }
const noOverflow = async (page, label) => {
  const wide = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
  assert(wide <= 1, `${label}: no horizontal overflow (${wide}px)`)
}
// pick an option of an Element Plus select (its dropdown may be teleported to <body>)
const choose = async (page, select, option) => {
  await select.click(); await sleep(250)
  await page.locator('.el-select-dropdown__item:visible', { hasText: option }).first().click(); await sleep(500)
}
const card = (page, id) => page.locator(`.modem-card[data-modem="${id}"]`)

try {
  const { ctx, page } = await open(1440, 900, 'light')

  step('one modem: nothing about several modems is shown')
  assert(await page.locator('[data-testid="modem-switch"]').count() === 0, 'no modem switch in the header')
  assert(await page.locator('[data-testid="modem-strip"]').count() === 0, 'no modem strip on the dashboard')
  await go(page, '/sms')
  assert(await page.locator('.modem-tag').count() === 0 && await page.locator('[data-testid="modem-filter"]').count() === 0, 'SMS: no modem tags, no modem filter')
  await go(page, '/calls')
  assert(await page.locator('.modem-tag').count() === 0 && await page.locator('[data-testid="modem-filter"]').count() === 0, 'calls: no modem tags, no modem filter')
  await go(page, '/extensions')
  await page.locator('tr', { hasText: '1002' }).locator('button', { hasText: '编辑' }).click(); await sleep(400)
  assert(await page.locator('[data-testid="ext-line"]').count() === 0, 'extension dialog has no outgoing line choice')
  await page.locator('.el-dialog:visible button', { hasText: '取消' }).click(); await sleep(300)

  step('modems page')
  await go(page, '/modems')
  assert(await page.locator('.el-menu-item.is-active', { hasText: '模组' }).count() === 1, 'sidebar has the modems entry, active')
  assert(await page.locator('.modem-card').count() === 1, 'one configured modem')
  const first = card(page, 'quectel0')
  const firstText = await first.innerText()
  assert(firstText.includes('模组 1') && firstText.includes('默认') && firstText.includes('1-4') && firstText.includes('EC20') && firstText.includes('中国移动') && firstText.includes('全部分机'), 'first modem: name, default, USB port, model, operator, rings every extension')
  assert(/1001（默认）/.test(firstText), 'extensions without a line of their own dial out through it')
  assert(await first.locator('button', { hasText: '移除' }).count() === 0 && await first.locator('button', { hasText: '停用' }).isDisabled(), 'the only modem cannot be removed or disabled')
  const detected = page.locator('[data-testid="detected"]')
  assert(await detected.innerText().then(t => t.includes('检测到 1 块') && t.includes('1-5') && t.includes('2c7c:0125')), 'the second modem is offered with its USB port and id')
  await shot(page, 'detected-light-desktop')

  step('add the second modem')
  await detected.locator('button', { hasText: '添加' }).click(); await sleep(400)
  const dlg = page.locator('.el-dialog:visible')
  await dlg.locator('[data-testid="modem-name"]').fill('副卡')
  await dlg.locator('.el-radio', { hasText: '指定分机' }).click(); await sleep(200)
  await dlg.locator('.el-checkbox', { hasText: '1002' }).click()
  assert(await dlg.innerText().then(t => t.includes('已按型号自动选择')), 'ports are preselected for a known model')
  await shot(page, 'add-dialog')
  await dlg.locator('button', { hasText: '添加' }).click(); await sleep(1500)
  assert(await page.locator('.modem-card').count() === 2 && await page.locator('[data-testid="detected"]').count() === 0, 'two configured modems, nothing left to add')
  const second = card(page, 'quectel1')
  const secondText = await second.innerText()
  assert(secondText.includes('副卡') && secondText.includes('中国联通') && secondText.includes('来电响铃\n1002\n') && secondText.includes('1-5') && await second.locator('.el-tag', { hasText: '默认' }).count() === 0, 'second modem: name, its own operator, rings 1002 only, not the default')
  assert(file('etc/quectel.conf').includes('[quectel1]') && file('etc/extensions.conf').includes('[ring-quectel1]\nexten => s,1,Dial(PJSIP/1002,45)'), 'driver configuration and dialplan carry the second modem')
  assert(file('data/panel-modems.list').trim().split('\n').length === 2, 'the host watchdog is told about both modems')
  assert(await page.locator('[data-testid="modem-switch"]').count() === 1, 'the header now has a modem switch')
  await sleep(3500)   // let the toast go away
  await shot(page, 'two-light-desktop')

  step('switching the current modem')
  await go(page, '/')
  const strip = page.locator('[data-testid="modem-strip"]')
  assert(await strip.locator('.modem-chip').count() === 2, 'dashboard lists both modems')
  assert(await page.locator('h1 + p').innerText().then(t => t.startsWith('模组 1')), 'dashboard shows the default modem first')
  await strip.locator('.modem-chip', { hasText: '副卡' }).click(); await sleep(1500)
  assert(await page.locator('h1 + p').innerText().then(t => t.startsWith('副卡')), 'dashboard follows the picked modem')
  assert(await page.locator('.ui-card', { hasText: '信号等级' }).first().innerText().then(t => t.includes('中国联通')), 'status card shows the second modem (its operator)')
  assert(await page.locator('[data-testid="modem-switch"]').innerText().then(t => t.includes('副卡')), 'header switch shows the picked modem')
  await shot(page, 'dashboard-second-light-desktop')
  await go(page, '/device')
  assert(await page.locator('[data-testid="device-modem"]').innerText() === '副卡', 'device page is about the picked modem (kept across pages)')
  await page.locator('.el-tabs__item', { hasText: '蜂窝网络' }).click(); await sleep(1200)
  assert(await page.locator('.el-tab-pane:visible').innerText().then(t => t.includes('LTE BAND 1') && t.includes('CHINA UNICOM')), 'cellular details come from the second modem')
  await page.locator('.el-tabs__item', { hasText: '原始输出' }).click(); await page.locator('.el-tab-pane:visible button', { hasText: '加载' }).click(); await sleep(700)
  assert(await page.locator('.el-tab-pane:visible').innerText().then(t => t.includes('quectel show device state quectel1')), 'raw output asks the driver about the second modem')
  await go(page, '/esim')
  assert(await page.locator('main').innerText().then(t => t.includes('副卡 · ') && t.includes('没有检测到 eSIM 卡')), 'eSIM page: the second modem has an ordinary SIM')
  await choose(page, page.locator('[data-testid="modem-switch"]'), '模组 1'); await sleep(1200)
  assert(await page.locator('main').innerText().then(t => t.includes('模组 1 · ') && t.includes('使用中') && t.includes('eUICC 芯片')), 'eSIM page: switching in the header reloads it for the first modem (eUICC with profiles)')
  // a full page load keeps the picked modem and labels the page from the start
  await choose(page, page.locator('[data-testid="modem-switch"]'), '副卡'); await sleep(600)
  await page.reload({ waitUntil: 'networkidle' }); await sleep(900)
  assert(await page.locator('main').innerText().then(t => t.includes('副卡 · ') && t.includes('没有检测到 eSIM 卡')) && await page.locator('[data-testid="modem-switch"]').innerText().then(t => t.includes('副卡')), 'after a reload the page is still about the picked modem')
  await choose(page, page.locator('[data-testid="modem-switch"]'), '模组 1'); await sleep(600)

  step('outgoing line of an extension')
  await go(page, '/extensions')
  await page.locator('tr', { hasText: '1002' }).locator('button', { hasText: '编辑' }).click(); await sleep(400)
  assert(await page.locator('[data-testid="ext-line"]').innerText().then(t => t.includes('跟随默认模组（模组 1）')), 'an extension follows the default modem until a line is chosen')
  await choose(page, page.locator('[data-testid="ext-line"]'), '副卡')
  await page.locator('.el-dialog:visible button', { hasText: '保存' }).click(); await sleep(1200)
  assert(await page.locator('tr', { hasText: '1002' }).innerText().then(t => t.includes('副卡') && !t.includes('（默认）')), 'extension 1002 dials out through the second modem')
  assert(await page.locator('tr', { hasText: '1001' }).innerText().then(t => t.includes('模组 1') && t.includes('（默认）')), 'extension 1001 follows the default modem')
  assert(file('etc/pjsip.conf').includes('[1002](lan-endpoint)\ncontext=from-lan-quectel1\n') && file('etc/extensions.conf').includes('[from-lan-quectel1]') && file('etc/extensions.conf').includes('Dial(Quectel/quectel1/${EXTEN},60)'), 'generated SIP configuration and dialplan route 1002 through the second modem')
  await shot(page, 'extensions-lines')

  step('SMS per modem')
  await go(page, '/sms')
  assert(await page.locator('.sms-thread .modem-tag').count() > 0 && await page.locator('[data-testid="modem-filter"]').innerText().then(t => t.includes('全部模组')), 'conversations say which modem they belong to; filter offered, showing every modem')
  const before = await page.locator('.sms-thread').count()
  await page.locator('button', { hasText: '新建短信' }).click(); await sleep(400)
  await choose(page, page.locator('[data-testid="sms-new-modem"]'), '副卡')
  await page.fill('.el-dialog:visible input[placeholder="+8613800138000"]', '10086')
  await page.fill('.el-dialog:visible textarea', 'CXYE')
  const attempts = []
  await page.route('**/api/sms/send', async route => {
    const payload = route.request().postDataJSON()
    attempts.push(payload)
    if (attempts.length === 1) return route.abort()
    if (attempts.length === 2) return route.fulfill({ json: { id: payload.id, status: 'failed', detail: '模块发送失败' } })
    await route.continue()
  })
  const submitNew = async () => {
    await page.locator('.el-dialog:visible button', { hasText: '发送' }).click()
    await page.locator('.el-message-box:visible').waitFor()
    assert(await page.locator('.el-message-box:visible').innerText().then(t => t.includes('「副卡」')), 'confirmation names the SIM card that will send')
    await confirm(page, '发送')
  }
  await submitNew()
  await submitNew()
  assert(attempts[0].id === attempts[1].id, 'retry after a lost new-message response keeps the id')
  assert(await page.locator('.el-message--error', { hasText: '模块发送失败' }).count() === 1 &&
    await page.locator('.el-dialog:visible textarea').inputValue() === 'CXYE', 'failed submission shows an error and preserves the draft')
  await submitNew()
  await page.unroute('**/api/sms/send')
  assert(attempts[2].id !== attempts[1].id && attempts.every(a => a.device === 'quectel1'), 'retry after a confirmed failure has a new id on the original modem')
  await sleep(1500)
  assert(await page.locator('.sms-thread').count() === before + 1, '10086 on the second modem is a conversation of its own')
  assert(await page.locator('.sms-thread', { hasText: '10086' }).count() === 2, 'the same number appears once per modem')
  assert(sql('data/panel-sms.sqlite3', "SELECT device FROM messages WHERE body='CXYE'") === 'quectel1', 'the message was sent through the second modem')
  // Hold the first modem's response until after switching back to the same number on the other SIM.
  let release
  const hold = new Promise(resolve => { release = resolve })
  const slow = '**/api/sms/messages?*device=quectel0*'
  await page.route(slow, async route => {
    const response = await route.fetch()
    await hold
    await route.fulfill({ response })
  })
  const threads = page.locator('.sms-thread', { hasText: '10086' })
  const delayed = page.waitForRequest(slow)
  await threads.filter({ hasText: '模组 1' }).click()
  await delayed
  await threads.filter({ hasText: '副卡' }).click()
  await page.locator('.sms-bubble-out', { hasText: 'CXYE' }).waitFor()
  const finished = page.waitForResponse(slow)
  release()
  await finished
  await page.unroute(slow)
  await sleep(300)
  assert(await page.locator('.sms-msg').count() === 1 && await page.locator('.sms-bubble-out', { hasText: 'CXYE' }).count() === 1, 'a late response cannot replace the current conversation')
  // a message arrives on the second SIM
  sql('data/panel-sms.sqlite3', "INSERT INTO messages (id, direction, number, body, created, status, detail, bark_status, device) VALUES (lower(hex(randomblob(16))), 'in', '10086', '您的余额为 23.50 元', strftime('%s','now'), 'received', '', 'disabled', 'quectel1')")
  await sleep(11000)
  assert(await page.locator('.sms-msg', { hasText: '余额为 23.50' }).count() === 1, 'an incoming message of the second modem shows up in its conversation')
  await page.fill('textarea[placeholder="输入短信内容，Enter 发送"]', 'CXLL'); await page.locator('.ui-card button', { hasText: '发送' }).click(); await sleep(400)
  await confirm(page, '发送'); await sleep(1200)
  assert(sql('data/panel-sms.sqlite3', "SELECT device FROM messages WHERE body='CXLL' AND direction='out' ORDER BY created DESC LIMIT 1") === 'quectel1', 'a reply leaves through the modem of the conversation')
  const retries = []
  await page.route('**/api/sms/send', async route => {
    const { id } = route.request().postDataJSON()
    if (!/^[a-f0-9]{32}$/.test(id)) throw new Error('invalid SMS id')
    retries.push(id)
    if (retries.length === 1) {
      sql('data/panel-sms.sqlite3', `INSERT INTO messages(id,direction,number,body,created,status,device) VALUES('${id}','out','10086','RETRY',strftime('%s','now'),'unknown','quectel1')`)
      return route.fulfill({ json: { id, status: 'unknown' } })
    }
    sql('data/panel-sms.sqlite3', "UPDATE messages SET status='submitted' WHERE body='RETRY'")
    await route.continue()
  })
  const reply = page.locator('textarea[placeholder="输入短信内容，Enter 发送"]')
  await reply.fill('RETRY')
  await reply.press('Enter')
  await confirm(page, '发送')
  await page.getByRole('button', { name: '重试原请求' }).click()
  await confirm(page, '发送')
  await page.unroute('**/api/sms/send')
  assert(retries.length === 2 && retries[0] === retries[1] && await reply.inputValue() === '' &&
    sql('data/panel-sms.sqlite3', "SELECT count(*) FROM messages WHERE body='RETRY'") === '1', 'an uncertain reply retries the same id and resolves to one submitted SMS')
  await sleep(3500)
  await shot(page, 'sms-light-desktop')
  await choose(page, page.locator('[data-testid="modem-filter"]'), '副卡'); await sleep(1200)
  assert(await page.locator('.sms-thread').count() === 1 && await page.locator('.sms-thread').innerText().then(t => t.includes('10086')), 'filter: only the conversations of the second modem')
  assert(await page.locator('a[href="/api/sms/export.csv?device=quectel1"]').count() === 1, 'export uses the selected modem')
  await choose(page, page.locator('[data-testid="modem-filter"]'), '全部模组'); await sleep(1200)
  assert(await page.locator('.sms-thread').count() === before + 1, 'filter: every modem again')
  const down = page.waitForEvent('download')
  await page.locator('a[href="/api/sms/export.csv"]').click()
  const csv = readFileSync(await (await down).path(), 'utf8')
  assert(csv.split('\n')[0].trim().endsWith(',模组') && csv.includes(',副卡'), 'CSV export has a modem column')

  step('older SMS with equal timestamps')
  sql('data/panel-sms.sqlite3', "WITH RECURSIVE seq(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM seq WHERE n<51) INSERT INTO messages(id,direction,number,body,created,status,device) SELECT printf('%032x',n),'in','10086','PAGE-'||n,strftime('%s','now'),'received','quectel0' FROM seq")
  await threads.filter({ hasText: '模组 1' }).click()
  await page.locator('button', { hasText: '加载更多' }).click()
  await page.locator('.sms-bubble-in', { hasText: /^PAGE-1$/ }).waitFor()
  const batch = await page.locator('.sms-bubble-in', { hasText: 'PAGE-' }).allTextContents()
  assert(batch.length === 51 && batch.every((b, i) => b === `PAGE-${i + 1}`), 'same-second pagination has neither a gap nor a duplicate')

  step('calls and incidents per modem')
  const now = Math.floor(Date.now() / 1000)
  sql('log/master.db', `INSERT INTO cdr(calldate,answered,ended,clid,src,dst,dcontext,channel,dstchannel,lastapp,lastdata,duration,billsec,disposition,uniqueid,linkedid,userfield) VALUES('${now - 30}.5','0.000000','${now - 12}.5','','13677778888','s','incoming-mobile','Quectel/quectel1-0100000077','PJSIP/1002-00000077','Dial','PJSIP/1002,45','18','0','NO ANSWER','e2e.m1','e2e.m1','')`)
  await go(page, '/calls'); await sleep(6000); await page.locator('button', { hasText: '刷新' }).click(); await sleep(900)
  const row = page.locator('.call-row', { hasText: '13677778888' })
  assert(await row.locator('.modem-tag').innerText() === '副卡', 'a call on the second modem is tagged with it')
  assert(await page.locator('.call-row', { hasText: '13901234567' }).first().locator('.modem-tag').innerText() === '模组 1', 'earlier calls belong to the first modem')
  await choose(page, page.locator('[data-testid="modem-filter"]'), '副卡'); await sleep(1000)
  assert(await page.locator('.call-row').count() === 1, 'filter: only the calls of the second modem')
  await row.locator('button[aria-label="发短信"]').click(); await sleep(1500)
  assert(page.url().includes('device=quectel1') && await page.locator('.sms-msg').count() === 0 && await page.locator('text=使用「副卡」的 SIM 卡发送').count() === 1, 'writing to a caller starts a conversation on the modem that was called')

  step('rebooting one modem leaves the other alone')
  await go(page, '/')
  await page.locator('[data-testid="modem-strip"] .modem-chip', { hasText: '副卡' }).click(); await sleep(1200)
  await go(page, '/device')
  await page.locator('button', { hasText: '重启模组' }).first().click(); await sleep(400)
  assert(await page.locator('.el-message-box').innerText().then(t => t.includes('「副卡」') && t.includes('其他模组不受影响')), 'confirmation names the modem')
  await confirm(page, '确定'); await sleep(7000)
  await go(page, '/modems')
  assert(await card(page, 'quectel1').innerText().then(t => t.includes('未连接')), 'the rebooted modem is reconnecting')
  assert(await card(page, 'quectel0').innerText().then(t => t.includes('空闲就绪')), 'the other modem stays ready')
  await shot(page, 'reboot-one')
  await go(page, '/incidents')
  const incident = page.locator('.el-table__row', { hasText: '用户主动执行模块维护' }).first()
  assert(await incident.locator('.modem-tag').innerText() === '副卡', 'the journal entry belongs to the rebooted modem')
  await choose(page, page.locator('[data-testid="modem-filter"]'), '模组 1'); await sleep(900)
  assert(await page.locator('.el-table__row .modem-tag', { hasText: '副卡' }).count() === 0 && await page.locator('.el-table__row').count() > 0, 'incident filter by modem')
  assert(await page.locator('a[href*="incidents.csv"]').getAttribute('href').then(h => h.includes('device=quectel0')), 'CSV export follows the filter')
  await sleep(18000)   // the simulated modem needs 20 s to come back
  await go(page, '/modems')
  assert(await card(page, 'quectel1').innerText().then(t => t.includes('空闲就绪')), 'the rebooted modem is ready again')

  step('default modem, disabling, removing')
  await card(page, 'quectel1').locator('button', { hasText: '设为默认' }).click(); await confirm(page, '设为默认'); await sleep(800)
  assert(await card(page, 'quectel1').locator('.el-tag', { hasText: '默认' }).count() === 1 && await card(page, 'quectel0').locator('.el-tag', { hasText: '默认' }).count() === 0, 'the second modem is the default now')
  assert(file('etc/extensions.conf').startsWith('[general]\nstatic=yes\nwriteprotect=yes\n[from-lan]') && /\[from-lan\][^\[]*Dial\(Quectel\/quectel1\//.test(file('etc/extensions.conf')), 'the default context dials through the new default modem')
  await card(page, 'quectel0').locator('button', { hasText: '设为默认' }).click(); await confirm(page, '设为默认'); await sleep(800)
  await card(page, 'quectel1').locator('button', { hasText: '停用' }).click(); await confirm(page, '停用'); await sleep(1200)
  assert(await card(page, 'quectel1').innerText().then(t => t.includes('已停用')), 'second modem disabled')
  assert(await page.locator('[data-testid="modem-switch"]').count() === 0, 'one modem in service: the header switch is gone')
  assert(!file('etc/quectel.conf').includes('[quectel1]') && !file('etc/pjsip.conf').includes('from-lan-quectel1'), 'driver no longer has it; extension 1002 is back on the default line')
  await go(page, '/sms')
  await page.locator('.sms-thread', { hasText: '副卡' }).first().click(); await sleep(900)
  assert(await page.locator('text=已停用或已移除，不能从这里发送').count() === 1 && await page.locator('textarea[placeholder="输入短信内容，Enter 发送"]').isDisabled(), 'conversations of a disabled modem are kept but cannot send')
  await go(page, '/modems')
  await card(page, 'quectel1').locator('button', { hasText: '启用' }).click(); await sleep(1500)
  assert(file('etc/quectel.conf').includes('[quectel1]') && file('etc/pjsip.conf').includes('[1002](lan-endpoint)\ncontext=from-lan-quectel1\n'), 'enabled again: the extension line comes back by itself')
  await card(page, 'quectel1').locator('button', { hasText: '编辑' }).click(); await sleep(400)
  await page.locator('.el-dialog:visible [data-testid="modem-name"]').fill('工作号')
  await page.locator('.el-dialog:visible .el-radio', { hasText: '全部分机' }).click()
  await page.locator('.el-dialog:visible button', { hasText: '保存' }).click(); await sleep(1200)
  assert(await card(page, 'quectel1').innerText().then(t => t.includes('工作号') && t.includes('全部分机')) && !file('etc/extensions.conf').includes('ring-quectel1'), 'renamed; rings every extension again')
  await shot(page, 'final-light-desktop')

  step('dark and mobile')
  const dark = await open(1440, 900, 'dark')
  await go(dark.page, '/modems'); await shot(dark.page, 'two-dark-desktop')
  await go(dark.page, '/'); await shot(dark.page, 'dashboard-dark-desktop')
  await dark.ctx.close()
  const mobile = await open(390, 844, 'light', { isMobile: true, hasTouch: true })
  for (const path of ['/', '/modems', '/sms', '/calls', '/extensions', '/incidents']) {
    await go(mobile.page, path)
    await noOverflow(mobile.page, 'mobile ' + path)
  }
  await go(mobile.page, '/modems'); await shot(mobile.page, 'two-light-mobile')
  assert(await mobile.page.locator('[data-testid="modem-switch"]').isVisible(), 'mobile header has the modem switch')
  await go(mobile.page, '/'); await shot(mobile.page, 'dashboard-light-mobile')
  await mobile.ctx.close()

  step('remove the second modem')
  await go(page, '/modems')
  await card(page, 'quectel1').locator('button', { hasText: '移除' }).click(); await confirm(page, '移除'); await sleep(1200)
  assert(await page.locator('.modem-card').count() === 1 && await page.locator('[data-testid="detected"]').count() === 1, 'removed: one modem left, the other is offered again')
  await go(page, '/sms')
  const gone = page.locator('.sms-thread .modem-tag', { hasText: 'quectel1' })
  assert(await gone.count() === 1 && await page.locator('.sms-thread .modem-tag').count() === 1, 'its conversation is kept and marked; the remaining modem needs no tags')
  await go(page, '/')
  assert(await page.locator('[data-testid="modem-strip"]').count() === 0 && await page.locator('h1 + p').innerText().then(t => t.startsWith('EC20')), 'dashboard is back to the single-modem view')
  await ctx.close()
} finally {
  await browser.close()
}
console.log(failures ? `E2E FAILED: ${failures}` : 'E2E PASS: all modem assertions passed')
process.exit(failures ? 1 : 0)
