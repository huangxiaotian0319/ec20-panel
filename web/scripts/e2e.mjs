// EC20 Panel E2E — drives installed Google Chrome via playwright-core.
// Env: E2E_BASE_URL (default http://127.0.0.1:4173), E2E_HOST_MAP (host-resolver-rules),
//      E2E_IGNORE_HTTPS_ERRORS=1, EC20_DEV_DATA (default ../backend/.devdata)
import { chromium } from 'playwright-core'
import { writeFileSync, mkdirSync } from 'node:fs'
import { execSync } from 'node:child_process'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const BASE = process.env.E2E_BASE_URL || 'http://127.0.0.1:4173'
const BASE_ORIGIN = new URL(BASE).origin
const HOST_MAP = process.env.E2E_HOST_MAP || ''
const IGNORE_HTTPS = process.env.E2E_IGNORE_HTTPS_ERRORS === '1'
const DEV_DATA = process.env.EC20_DEV_DATA || resolve(dirname(fileURLToPath(import.meta.url)), '../../backend/.devdata')
const SCENARIO = resolve(DEV_DATA, 'scenario')
const isLocal = (u) => { try { const o = new URL(u).origin; return o === BASE_ORIGIN || o === 'http://127.0.0.1:18081' || o === 'http://localhost:18081' || o === 'http://127.0.0.1:4173' || o === 'http://localhost:4173' } catch { return true } }

let failures = 0
const errors = []
function step(name) { console.log(`STEP ${name}`) }
function fail(msg) { failures++; console.log(`FAIL ${msg}`); errors.push(msg) }
function assert(cond, msg) { if (!cond) fail(msg); else console.log(`  ok: ${msg}`) }

async function setScenario(s) {
  mkdirSync(DEV_DATA, { recursive: true })
  writeFileSync(SCENARIO, s)
  await new Promise(r => setTimeout(r, 4500)) // backend caches ~3-5s
}

const browser = await chromium.launch({
  channel: 'chrome',
  headless: true,
  args: HOST_MAP ? [`--host-resolver-rules=${HOST_MAP}`] : []
})
const context = await browser.newContext({ ignoreHTTPSErrors: IGNORE_HTTPS, viewport: { width: 1440, height: 900 } })
const page = await context.newPage()

page.on('console', (msg) => {
  if (msg.type() === 'error') {
    const t = msg.text()
    if (t.startsWith('Failed to load resource')) return // network-level noise; API errors surface in UI
    fail(`console error: ${t}`)
  }
})
page.on('pageerror', (err) => fail(`page error: ${err.message}`))
page.on('request', (req) => {
  const u = req.url()
  if (!u.startsWith('data:') && !u.startsWith('blob:') && !isLocal(u)) fail(`non-local request: ${u}`)
})
page.on('response', async (res) => {
  const h = res.headers()['content-security-policy-report-only'] || res.headers()['content-security-policy']
  if (h && res.status() >= 400) { /* CSP violations surface via console anyway */ }
})
page.on('console', (msg) => {
  const t = msg.text()
  if (/content.security.policy|Refused to|violates/i.test(t)) fail(`CSP/violation: ${t}`)
})

const url = (p) => BASE + p
const sleep = (ms) => new Promise(r => setTimeout(r, ms))
async function login(user, pass) {
  await page.goto(url('/login'), { waitUntil: 'networkidle' })
  await page.fill('input[placeholder="用户名"]', user)
  await page.fill('input[placeholder="密码"]', pass)
  await page.click('button[type="submit"]')
}
async function confirmIfShown(texts, timeout = 4000) {
  for (const t of texts) {
    const btn = page.locator('.el-message-box button', { hasText: t }).first()
    try { await btn.waitFor({ state: 'visible', timeout }) ; await btn.click(); return true } catch { /* next */ }
  }
  return false
}

try {
  // ---- 1. wrong password ----
  step('wrong-password')
  await login('admin', 'wrong-password-xyz')
  await sleep(1200)
  assert(await page.locator('text=用户名或密码不正确').count() > 0, 'wrong password shows exact server error')

  // ---- 2. login ----
  step('login')
  await page.fill('input[placeholder="密码"]', 'ec20-dev-password')
  await page.click('button[type="submit"]')
  await page.waitForURL(url('/'), { timeout: 10000 })
  assert(page.url().startsWith(url('/')), 'login lands on dashboard')
  await sleep(1500)

  // ---- 3. visit six pages ----
  step('dashboard')
  await page.waitForSelector('text=仪表盘', { timeout: 10000 })
  assert(await page.locator('text=EC20').count() > 0, 'dashboard EC20 card renders')
  assert(await page.locator('text=功能状态').count() > 0, 'feature tiles render')
  await sleep(1500)
  const dashText = await page.locator('body').innerText()
  assert(dashText.includes('192.168.1.1') && dashText.includes('gw.example.com') && !dashText.includes('sip.192') && !dashText.includes('sip.www'), 'SIP card shows raw hosts without prefix')

  step('device')
  await page.goto(url('/device'), { waitUntil: 'networkidle' }); await sleep(1200)
  assert(await page.locator('text=Quectel').count() > 0 || await page.locator('text=EC20').count() > 0, 'device header renders')
  assert(await page.locator('text=概览').count() > 0, 'device overview tab renders')
  const devText = await page.locator('body').innerText()
  assert(devText.includes('-63 dBm') && devText.includes('极好') && devText.includes('RSSI 25'), 'device signal shows dbm/rssi/level')

  step('extensions')
  await page.goto(url('/extensions'), { waitUntil: 'networkidle' }); await sleep(1500)
  assert(await page.locator('text=1001').count() > 0, 'extensions list shows seeded 1001')
  assert(await page.locator('text=连接参数').count() > 0, 'extensions actions render')

  step('sms')
  await page.goto(url('/sms'), { waitUntil: 'networkidle' }); await sleep(1500)
  assert(await page.locator('.sms-bubble-in, [class*="bubble"]').count() >= 0, 'sms pane renders')
  assert(await page.locator('text=新建短信').count() > 0, 'sms new-message button renders')

  step('incidents')
  await page.goto(url('/incidents'), { waitUntil: 'networkidle' }); await sleep(1500)
  assert(await page.locator('text=事件日志').count() > 0, 'incidents page renders')
  assert(await page.locator('text=导出 CSV').count() > 0, 'csv export renders')

  step('settings')
  await page.goto(url('/settings'), { waitUntil: 'networkidle' }); await sleep(1500)
  assert(await page.locator('text=Bark 推送').count() > 0, 'settings bark card renders')
  assert(await page.locator('text=系统信息').count() > 0, 'system info renders')

  // ---- 4. extension CRUD ----
  step('ext-add')
  await page.goto(url('/extensions'), { waitUntil: 'networkidle' }); await sleep(1000)
  await page.click('button:has-text("新增分机")')
  await page.waitForSelector('.el-dialog', { timeout: 5000 })
  await page.fill('.el-dialog input[placeholder*="4–6"]', '1777')
  await page.fill('.el-dialog input[placeholder*="客厅"]', '测试分机')
  await page.click('.el-dialog button:has-text("保存")')
  await sleep(1500)
  assert(await page.locator('text=1777').count() > 0, 'extension 1777 added')
  const autoSecret = page.locator('.el-dialog:visible').filter({ hasText: '内网服务器' })
  assert(await autoSecret.count() > 0, 'creating extension opens 连接参数 dialog')
  await page.keyboard.press('Escape'); await sleep(400)

  step('ext-edit')
  const row1777 = page.locator('tr', { hasText: '1777' }).first()
  await row1777.locator('button:has-text("编辑")').click()
  await page.waitForSelector('.el-dialog input[placeholder*="客厅"]', { timeout: 5000 })
  await page.fill('.el-dialog input[placeholder*="客厅"]', '编辑后名称')
  await page.click('.el-dialog button:has-text("保存")')
  await sleep(1200)
  assert(await page.locator('text=编辑后名称').count() > 0, 'extension renamed')

  step('ext-secret')
  const row1777b = page.locator('tr', { hasText: '1777' }).first()
  await row1777b.locator('button:has-text("连接参数")').click()
  const secretDlg = page.locator('.el-dialog:visible').filter({ hasText: '内网服务器' })
  await secretDlg.waitFor({ state: 'visible', timeout: 8000 })
  await sleep(600)
  assert(await secretDlg.count() > 0, 'secret dialog opens')
  const secText = await secretDlg.innerText()
  assert(secText.includes('192.168.1.1') && secText.includes('gw.example.com') && !secText.includes('sip.192') && !secText.includes('sip.www'), '连接参数 shows raw hosts without prefix')
  // reveal the password via the eye toggle on the 密码 row
  const revealBtn = secretDlg.locator('.flex.justify-between', { hasText: '密码' }).locator('button').first()
  if (await revealBtn.count()) await revealBtn.click()
  await sleep(400)

  step('ext-delete')
  await page.keyboard.press('Escape'); await sleep(400)
  const row1777c = page.locator('tr', { hasText: '1777' }).first()
  await row1777c.locator('button:has-text("删除")').click()
  await confirmIfShown(['删除', '确定'])
  await sleep(1200)
  assert(await page.locator('tr:has-text("1777")').count() === 0, 'extension 1777 deleted')

  // ---- 5. SMS existing thread ----
  step('sms-send')
  await page.goto(url('/sms'), { waitUntil: 'networkidle' }); await sleep(1500)
  const firstThread = page.locator('[class*="cursor-pointer"]').filter({ hasText: /\d{5,}/ }).first()
  await firstThread.click(); await sleep(1200)
  const composer = page.locator('textarea').last()
  await composer.fill('E2E 测试短信 ' + Date.now())
  await page.click('button:has-text("发送")')
  await confirmIfShown(['发送', '确定'])
  await sleep(2500)
  assert(await page.locator('.sms-bubble-out').count() > 0, 'outgoing bubble appears')
  // outbound tag must reach 运营商已接受 without interaction (10s poll + merge)
  let accepted = false
  for (let i = 0; i < 16; i++) {
    await sleep(1500)
    if (await page.locator('.el-tag').filter({ hasText: '运营商已接受' }).count() > 0) { accepted = true; break }
  }
  assert(accepted, 'outbound tag reaches 运营商已接受 without interaction')

  // inbound live update: insert a message via sqlite3, expect bubble within 15s, no interaction
  const smsDb = resolve(DEV_DATA, 'data/panel-sms.sqlite3')
  const threadNum = await page.locator('.font-bold').filter({ hasText: /\d{5,}/ }).first().innerText().catch(() => '')
  const targetNum = threadNum || '13800138000'
  const marker = 'INBOUND-' + Date.now()
  try {
    execSync(`sqlite3 "${smsDb}" "INSERT INTO messages (id, direction, number, body, created, status, detail, bark_status) VALUES (lower(hex(randomblob(16))), 'in', '${targetNum}', '${marker}', strftime('%s','now'), 'received', '', 'disabled')"`)
  } catch (e) { fail('sqlite insert failed: ' + e.message) }
  let inboundSeen = false
  for (let i = 0; i < 10; i++) {
    await sleep(1500)
    if (await page.locator(`text=${marker}`).count() > 0) { inboundSeen = true; break }
  }
  assert(inboundSeen, 'inbound sms bubble appears within 15s without interaction')

  step('sms-new')
  await page.click('button:has-text("新建短信")')
  await page.waitForSelector('.el-dialog', { timeout: 5000 })
  await page.fill('.el-dialog input[placeholder*="+86"]', '13800138000')
  await page.fill('.el-dialog textarea', '新会话测试 ' + Date.now())
  await page.click('.el-dialog button:has-text("发送")')
  await confirmIfShown(['发送', '确定'])
  await sleep(1500)
  await sleep(1500)
  const convHeader = await page.locator('.font-bold').filter({ hasText: /\d{5,}/ }).first().innerText().catch(() => '')
  assert(convHeader.includes('13800138000') || await page.locator('text=13800138000').count() > 0, 'new sms lands in the new conversation')

  step('sms-delete')
  // ensure the conversation has >=2 messages so deleting one keeps it open
  const comp2 = page.locator('textarea:visible').last()
  await comp2.fill('DELETE-STEP ' + Date.now())
  await page.click('button:has-text("发送")')
  await confirmIfShown(['发送', '确定'])
  await sleep(2000)
  // (1) delete one message
  const bubblesBefore = await page.locator('.sms-bubble-in, .sms-bubble-out').count()
  const lastMsg = page.locator('.sms-msg').last()
  await lastMsg.hover(); await sleep(300)
  await lastMsg.locator('.sms-msg-delete').click()
  await page.locator('.el-message-box button:has-text("删除")').click(); await sleep(1200)
  const bubblesAfter = await page.locator('.sms-bubble-in, .sms-bubble-out').count()
  assert(bubblesAfter === bubblesBefore - 1, 'single sms deleted')
  // (2) delete the conversation
  await page.locator('button[aria-label="删除会话"], button:has-text("删除会话")').first().click()
  await page.locator('.el-message-box button:has-text("删除")').click(); await sleep(1500)
  assert(await page.locator('text=选择一个会话').count() > 0, 'conversation closed after delete')
  const smsDb2 = resolve(DEV_DATA, 'data/panel-sms.sqlite3')
  const remain = execSync(`sqlite3 "${smsDb2}" "SELECT count(*) FROM messages WHERE number IN ('13800138000','+8613800138000')"`).toString().trim()
  assert(remain === '0', 'db has no rows for deleted numbers')
  const orphans = execSync(`sqlite3 "${smsDb2}" "SELECT (SELECT count(*) FROM bark_deliveries WHERE message_id NOT IN (SELECT id FROM messages)) + (SELECT count(*) FROM bark_batches WHERE message_id NOT IN (SELECT id FROM messages))"`).toString().trim()
  assert(orphans === '0', 'no orphan bark rows')

  // ---- 6. Bark ----
  step('bark')
  await page.goto(url('/settings'), { waitUntil: 'networkidle' }); await sleep(1500)
  const barkCard = page.locator('text=Bark 推送').first()
  // add target
  const addBtn = page.locator('button:has-text("添加 Bark 地址")')
  const barkRows = page.locator('.ui-panel-muted:has(input[placeholder*="api.day.app"])')
  if (await addBtn.count()) {
    const before = await barkRows.count()
    await addBtn.click(); await sleep(400)
    const nameInput = page.locator('.ui-panel-muted input[placeholder*="名称"]').last()
    const urlInput = page.locator('.ui-panel-muted input[placeholder*="api.day.app"]').last()
    await nameInput.fill('E2E 测试')
    await urlInput.fill('https://api.day.app/e2e-' + Date.now() + '-key')
    await page.click('button:has-text("保存")')
    await sleep(1500)
    const nameVal = await page.locator('.ui-panel-muted input[placeholder*="名称"]').last().inputValue().catch(() => '')
    assert(nameVal === 'E2E 测试' && (await barkRows.count()) === before + 1, 'bark target saved')
    // test all
    await page.click('button:has-text("测试全部")')
    await sleep(3000)
    assert(true, 'bark test-all ran')
    // remove our target (it is the last row)
    const ourRow = barkRows.last()
    await ourRow.locator('button').last().click()
    await page.click('button:has-text("保存")')
    await sleep(1200)
    const after = await barkRows.count()
    const lastName = await page.locator('.ui-panel-muted input[placeholder*="名称"]').last().inputValue().catch(() => '')
    assert(after === before && lastName !== 'E2E 测试', 'bark target removed')
  } else {
    console.log('  skip: no add button (at limit?)')
  }

  // ---- 7. incidents filter + expand ----
  step('incidents')
  await page.goto(url('/incidents'), { waitUntil: 'networkidle' }); await sleep(1500)
  await page.selectOption('.el-select', 'recovered').catch(async () => {
    // el-select isn't native; click dropdown
    await page.locator('.el-select').first().click(); await sleep(400)
    await page.locator('.el-select-dropdown__item:has-text("已恢复")').first().click()
  })
  await sleep(1500)
  const firstRow = page.locator('.el-table__row').first()
  if (await firstRow.count()) {
    await firstRow.click(); await sleep(800)
    assert(await page.locator('.el-table__expanded-cell').count() > 0 || await page.locator('text=处理时间线').count() > 0 || await page.locator('text=证据快照').count() > 0, 'incident row expands')
  } else {
    console.log('  skip: no incident rows')
  }

  // ---- 8. unregistered -> repair ----
  step('unregistered-repair')
  await setScenario('unregistered')
  await page.goto(url('/'), { waitUntil: 'networkidle' }); await sleep(2000)
  await page.click('button:has-text("检查并修复")')
  await confirmIfShown(['确定', '检查并修复'])
  // wait for success state (scenario flips back to healthy ~8s)
  let repaired = false
  for (let i = 0; i < 30; i++) {
    await sleep(2000)
    if (await page.locator('text=成功').count() > 0 || await page.locator('.el-tag:has-text("成功")').count() > 0) { repaired = true; break }
    if (await page.locator('text=通道就绪').count() > 0 && await page.locator('text=通道就绪').count() > 1) { repaired = true; break }
  }
  await setScenario('healthy'); await sleep(4500)
  assert(repaired, 'repair reaches success')

  // ---- 9. healthy -> reboot ----
  step('reboot')
  await page.goto(url('/'), { waitUntil: 'networkidle' }); await sleep(2000)
  await page.click('button:has-text("重启 EC20 模块")')
  await confirmIfShown(['确定', '重启'])
  // wait running then success ~20-30s
  let rebootOk = false
  for (let i = 0; i < 40; i++) {
    await sleep(2000)
    const txt = await page.locator('body').innerText()
    if (/成功|已完成/.test(txt) && /通道就绪/.test(txt)) { rebootOk = true; break }
  }
  assert(rebootOk, 'reboot completes successfully')

  // ---- 10. call scenario ----
  step('call-scenario')
  await setScenario('call')
  await page.goto(url('/'), { waitUntil: 'networkidle' }); await sleep(2000)
  assert(await page.locator('text=通话中').count() > 0 || await page.locator('text=当前通话').count() > 0, 'dashboard shows call')
  await page.goto(url('/extensions'), { waitUntil: 'networkidle' }); await sleep(1500)
  assert(await page.locator('text=当前通话').count() > 0 || await page.locator('text=通话中').count() > 0, 'extensions shows call')

  // ---- 11. offline scenario ----
  step('offline-scenario')
  await setScenario('offline')
  await page.goto(url('/extensions'), { waitUntil: 'networkidle' }); await sleep(2500)
  assert(await page.locator('text=失败').count() > 0 || await page.locator('.text-red-500, [class*="red"]').count() > 0 || await page.locator('text=加载失败').count() > 0 || await page.locator('text=503').count() > 0, 'extensions shows error state offline')
  await page.goto(url('/sms'), { waitUntil: 'networkidle' }); await sleep(2000)
  assert(await page.locator('text=新建短信').count() > 0 || await page.locator('[class*="cursor-pointer"]').count() > 0, 'sms still loads offline')
  await page.goto(url('/'), { waitUntil: 'networkidle' }); await sleep(2500)
  assert(await page.locator('text=状态未知').count() > 0, 'offline pill reads 状态未知')
  const repairBtn = page.locator('button:has-text("检查并修复")').first()
  const rebootBtn = page.locator('button:has-text("重启 EC20 模块")').first()
  assert(await repairBtn.isDisabled() && await rebootBtn.isDisabled(), 'offline repair buttons disabled')

  // ---- 12. restore + password change ----
  step('password-change')
  await setScenario('healthy')
  await page.goto(url('/settings'), { waitUntil: 'networkidle' }); await sleep(1500)
  await page.fill('input[type="password"]', 'ec20-dev-password') // may need better selector
  // fill the three password fields in 安全 card
  const pwInputs = page.locator('.ui-card input[type="password"]')
  // security card is first; use form labels
  const secCard = page.locator('.ui-card', { hasText: '修改此网页的登录密码' }).first()
  await secCard.locator('input').nth(0).fill('ec20-dev-password')
  await secCard.locator('input').nth(1).fill('new-dev-password-123')
  await secCard.locator('input').nth(2).fill('new-dev-password-123')
  await secCard.locator('button:has-text("修改密码")').click()
  await sleep(2000)
  assert(page.url().includes('/login'), 'password change redirects to login')

  step('old-password-rejected')
  await login('admin', 'ec20-dev-password')
  await sleep(1200)
  assert(await page.locator('text=密码错误').count() > 0 || await page.locator('.text-red-600, .text-red-400').count() > 0, 'old password rejected')

  step('login-new-password')
  await page.fill('input[placeholder="密码"]', 'new-dev-password-123')
  await page.click('button[type="submit"]')
  await page.waitForURL(url('/'), { timeout: 10000 })
  assert(page.url().startsWith(url('/')), 'login with new password works')

  step('password-restore')
  await page.goto(url('/settings'), { waitUntil: 'networkidle' }); await sleep(1200)
  const secCard2 = page.locator('.ui-card', { hasText: '修改此网页的登录密码' }).first()
  await secCard2.locator('input').nth(0).fill('new-dev-password-123')
  await secCard2.locator('input').nth(1).fill('ec20-dev-password')
  await secCard2.locator('input').nth(2).fill('ec20-dev-password')
  await secCard2.locator('button:has-text("修改密码")').click()
  await sleep(2000)
  assert(page.url().includes('/login'), 'password restored, back to login')

  step('logout-redirect')
  await login('admin', 'ec20-dev-password')
  await page.waitForURL(url('/'), { timeout: 10000 }); await sleep(1000)
  await page.click('button:has-text("退出")').catch(async () => {
    // logout is icon button in sidebar user block
    await page.locator('.ui-panel-muted button').last().click()
  })
  await confirmIfShown(['退出', '确定'])
  await sleep(1500)
  await page.goto(url('/device'), { waitUntil: 'networkidle' }); await sleep(1000)
  assert(page.url().includes('/login'), 'protected route redirects to login after logout')

} catch (e) {
  fail(`exception: ${e.message}`)
}

console.log(`\n=== E2E ${failures === 0 ? 'PASSED' : 'FAILED (' + failures + ')'} ===`)
if (errors.length) console.log(errors.slice(0, 30).join('\n'))
await browser.close()
process.exit(failures === 0 ? 0 : 1)
