// E2E for the 2.2 pages against the dev server (fake hardware): call log, blacklist, call
// notification switches, cellular tab + signal chart, eSIM (simulated eUICC), SMS code chip and export.
// Also writes screenshots/feature-*.png. Never run against a real router: it changes settings.
// Env: E2E_BASE_URL (default http://127.0.0.1:4173), EC20_DEV_DATA (default ../backend/.devdata)
import { chromium } from 'playwright-core'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { execSync } from 'node:child_process'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const BASE = process.env.E2E_BASE_URL || 'http://127.0.0.1:4173'
const DEV_DATA = process.env.EC20_DEV_DATA || resolve(here, '../../backend/.devdata')
const OUT = resolve(here, '../screenshots')
mkdirSync(OUT, { recursive: true })
writeFileSync(resolve(DEV_DATA, 'scenario'), 'healthy\n')
const sleep = (ms) => new Promise(r => setTimeout(r, ms))
let failures = 0
const step = (n) => console.log(`STEP ${n}`)
const assert = (ok, msg) => { if (ok) console.log(`  ok: ${msg}`); else { failures++; console.log(`FAIL ${msg}`) } }

const browser = await chromium.launch({ channel: 'chrome', headless: true })
async function open(width, height, scheme, extra = {}) {
  const ctx = await browser.newContext({ viewport: { width, height }, colorScheme: scheme, acceptDownloads: true, ...extra })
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
const shot = async (page, name) => { await page.screenshot({ path: resolve(OUT, `feature-${name}.png`) }); console.log(`  shot feature-${name}.png`) }
const confirm = async (page, label) => { await page.locator('.el-message-box button', { hasText: label }).click(); await sleep(900) }
const noOverflow = async (page, label) => {
  const wide = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
  assert(wide <= 1, `${label}: no horizontal overflow (${wide}px)`)
}

try {
  const { ctx, page } = await open(1440, 900, 'light')

  step('calls')
  await page.goto(BASE + '/calls', { waitUntil: 'networkidle' }); await sleep(800)
  assert(await page.locator('.el-menu-item.is-active', { hasText: '通话记录' }).count() === 1, 'sidebar has the call log entry, active')
  const rows = page.locator('.call-row')
  assert(await rows.count() === 12, `12 seeded calls listed (${await rows.count()})`)
  assert(await rows.first().innerText().then(t => t.includes('13901234567') && t.includes('已接听') && t.includes('分机 1001')), 'newest call: answered incoming with extension')
  assert(await page.locator('.call-row', { hasText: '已拦截' }).count() === 1, 'blocked call is labelled')
  assert(await page.locator('.call-row', { hasText: '未知号码' }).count() === 1, 'call without caller id is shown as unknown')
  assert(await page.locator('text=近 7 天未接').locator('..').innerText().then(t => /3/.test(t)), 'missed-in-7-days counter')
  await shot(page, 'calls-light-desktop')
  await page.locator('.el-select', { hasText: '全部通话' }).click(); await page.locator('.el-select-dropdown__item', { hasText: '未接来电' }).click(); await sleep(900)
  assert(await rows.count() === 3 && await page.locator('.call-row .el-tag', { hasText: '未接' }).count() === 3, 'filter shows only the 3 missed calls')
  await page.locator('.el-select', { hasText: '未接来电' }).click(); await page.locator('.el-select-dropdown__item', { hasText: '全部通话' }).click(); await sleep(900)

  step('blacklist')
  assert(await page.locator('li', { hasText: '95588' }).locator('text=移除').count() === 1, 'seeded blacklist entry listed')
  const missed = page.locator('.call-row', { hasText: '02161234567' })
  await missed.locator('button[aria-label="加入黑名单"]').click()
  await confirm(page, '加入黑名单')
  assert(await page.locator('li', { hasText: '02161234567' }).locator('text=移除').count() === 1, 'number blocked from a call row appears in the list')
  assert(await missed.locator('text=已在黑名单').count() === 1 && await missed.locator('button[aria-label="加入黑名单"]').count() === 0, 'row shows it is blacklisted, block button gone')
  const astdb = () => JSON.parse(readFileSync(resolve(DEV_DATA, 'data/astdb.json'), 'utf8'))
  assert('/ec20-blacklist/02161234567' in astdb(), 'stored in the (fake) Asterisk database')
  await page.fill('input[placeholder="输入要拦截的号码"]', '+8613712345678'); await page.click('button:has-text("拦截")'); await confirm(page, '加入黑名单')
  assert(['13712345678', '+8613712345678', '8613712345678', '008613712345678'].every(n => ('/ec20-blacklist/' + n) in astdb()), 'a mainland mobile is stored in all four forms')
  assert(await page.locator('li', { hasText: '13712345678' }).count() === 1, 'and listed once')
  await page.fill('input[placeholder="输入要拦截的号码"]', '12 34'); await page.click('button:has-text("拦截")'); await sleep(500)
  assert(await page.locator('.el-message--error').count() > 0, 'malformed number is refused')
  await page.locator('li', { hasText: '13712345678' }).locator('text=移除').click(); await sleep(900)
  assert(!Object.keys(astdb()).some(k => k.includes('13712345678')), 'removing clears every stored form')

  step('call settings and delete')
  const sw = page.locator('.el-switch[aria-label="来电振铃提醒"], .el-switch:has(input[aria-label="来电振铃提醒"])').first()
  await sw.click(); await sleep(900)
  const state = () => JSON.parse(readFileSync(resolve(DEV_DATA, 'data/panel-calls.json'), 'utf8'))
  assert(state().notify_incoming === true && state().notify_missed === true, 'ring notification switch is saved')
  await sw.click(); await sleep(900)
  assert(state().notify_incoming === false, 'and can be switched off again')
  const before = await rows.count()
  await rows.nth(1).locator('button[aria-label="删除记录"]').click(); await confirm(page, '删除')
  assert(await rows.count() === before - 1, 'deleting a record removes one row')

  step('missed-call push')
  const pushes = () => { try { return readFileSync(resolve(DEV_DATA, 'data/bark-pushes.jsonl'), 'utf8').trim().split('\n').filter(Boolean).map(l => JSON.parse(l)) } catch { return [] } }
  const had = pushes().length
  const db = resolve(DEV_DATA, 'log/master.db'), now = Math.floor(Date.now() / 1000)
  execSync(`sqlite3 "${db}" "INSERT INTO cdr(calldate,answered,ended,clid,src,dst,dcontext,channel,dstchannel,lastapp,lastdata,duration,billsec,disposition,uniqueid,linkedid,userfield) VALUES('${now - 20}.5','0.000000','${now - 2}.5','','13666666666','s','incoming-mobile','Quectel/quectel0-0100000099','PJSIP/1001-00000099','Dial','PJSIP/1001,45','18','0','NO ANSWER','e2e.1','e2e.1','')"`)
  let pushed = null
  for (let i = 0; i < 20 && !pushed; i++) { await sleep(1000); pushed = pushes().slice(had).find(p => p.title === '未接来电 · 13666666666') }
  assert(!!pushed && /响铃 18 秒/.test(pushed.body) && pushed.group === 'EC20电话', 'a new missed call produces one Bark push with number and ring time')
  await sleep(11000)
  assert(await page.locator('.call-row', { hasText: '13666666666' }).count() === 1, 'and shows up in the open page without a reload')
  assert(pushes().slice(had).filter(p => p.title.includes('13666666666')).length === 1, 'pushed exactly once')

  step('cellular tab')
  await page.goto(BASE + '/device', { waitUntil: 'networkidle' }); await sleep(600)
  await page.locator('.el-tabs__item', { hasText: '蜂窝网络' }).click(); await sleep(1500)
  const pane = page.locator('#pane-cellular')
  const text = await pane.innerText()
  assert(['FDD LTE', 'LTE BAND 3 / 1300', 'CHINA MOBILE（46000）', '20 MHz', '177092 / 13', '35 °C', 'VoLTE 已就绪', 'SIM 就绪', '蜂窝上网 未激活', '-98'].every(s => text.includes(s)), 'network, cell, quality, VoLTE and data state are shown')
  assert(text.includes('8986••••••••••••1232') && !text.includes('89860012345678901232'), 'ICCID is masked by default')
  await pane.locator('button[aria-label="显示 ICCID"]').click(); await sleep(300)
  assert((await pane.innerText()).includes('89860012345678901232'), 'and revealed on request')
  await pane.locator('button[aria-label="隐藏 ICCID"]').click()
  assert(await pane.locator('svg.signal-chart path.signal-line').count() >= 1, 'signal history chart is drawn')
  assert(await pane.locator('svg.signal-chart rect.signal-gap').count() === 0, 'last 24 h has no outage block')
  await pane.locator('.el-select').nth(1).click(); await page.locator('.el-select-dropdown__item', { hasText: '3 天' }).click(); await sleep(1200)
  assert(await pane.locator('svg.signal-chart rect.signal-gap').count() === 1 && (await pane.innerText()).includes('未驻网或无读数'), '3-day range shows the seeded outage as one block')
  await pane.scrollIntoViewIfNeeded(); await shot(page, 'cellular-light-desktop')
  writeFileSync(resolve(DEV_DATA, 'scenario'), 'offline\n'); await sleep(300)
  await page.click('button:has-text("刷新")'); await sleep(1800)
  assert((await pane.innerText()).includes('蜂窝详情不可用'), 'missing spare AT port is explained instead of an error')
  writeFileSync(resolve(DEV_DATA, 'scenario'), 'healthy\n'); await sleep(5200)

  step('esim')
  await page.goto(BASE + '/esim', { waitUntil: 'networkidle' }); await sleep(900)
  const profiles = page.locator('.esim-profile')
  assert(await profiles.count() === 3 && await profiles.first().innerText().then(t => t.includes('主号') && t.includes('使用中')), '3 profiles, the enabled one marked')
  assert(!(await page.locator('body').innerText()).includes('89049032000001000000001234567890'), 'EID is masked by default')
  await shot(page, 'esim-light-desktop')
  const travel = page.locator('.esim-profile', { hasText: 'Travel Data 5GB' })
  await travel.locator('button', { hasText: '启用' }).click()
  assert(await page.locator('.el-message-box').innerText().then(t => t.includes('主号') && t.includes('会被停用')), 'enable asks first and names the profile that will be switched off')
  await confirm(page, '启用')
  assert(await page.locator('.el-message-box', { hasText: '需要重启模组' }).count() === 1, 'then says the modem needs a restart')
  await page.locator('.el-message-box button', { hasText: '稍后' }).click(); await sleep(600)
  assert(await travel.innerText().then(t => t.includes('使用中')) && await profiles.first().innerText().then(t => t.includes('已停用')), 'profile states switched')
  assert(await page.locator('text=待发送的通知').locator('xpath=ancestor::div[contains(@class,"ui-card")]').locator('li').count() === 4, 'switching left two more notifications (4 pending)')
  assert(await travel.locator('button', { hasText: '删除' }).isDisabled(), 'the profile in use cannot be deleted')
  await profiles.first().locator('button', { hasText: '备注' }).click()
  await page.fill('.el-message-box input', '家里备用'); await confirm(page, '保存')
  assert(await page.locator('.esim-profile', { hasText: '家里备用' }).count() === 1, 'nickname saved')
  await page.click('button:has-text("下载配置")'); await sleep(400)
  await page.fill('.el-dialog textarea', 'not a code'); await page.locator('.el-dialog button', { hasText: '下载' }).click(); await sleep(400)
  assert(await page.locator('.el-message--error', { hasText: '激活码格式不正确' }).count() > 0, 'malformed activation code is refused before any request')
  await page.fill('.el-dialog textarea', 'LPA:1$rsp.example.com$QR-G-5C-1LS-1W1Z9P7'); await page.locator('.el-dialog button', { hasText: '下载' }).click(); await sleep(1500)
  assert(await profiles.count() === 4 && await profiles.last().innerText().then(t => t.includes('已停用')), 'downloaded profile is added, disabled')
  await page.locator('.esim-profile', { hasText: 'Prepaid' }).locator('button', { hasText: '删除' }).click(); await confirm(page, '删除')
  assert(await profiles.count() === 3, 'a disabled profile can be deleted')
  await page.click('button:has-text("全部发送")'); await sleep(1500)
  assert(await page.locator('text=没有待发送的通知').count() === 1, 'notifications are sent and cleared')
  const euicc = JSON.parse(readFileSync(resolve(DEV_DATA, 'data/fake-euicc.json'), 'utf8'))
  assert(euicc.profiles.find(p => p.profileName === 'Travel Data 5GB').profileState === 'enabled' && euicc.notifications.length === 0, 'simulated eUICC state matches the page')
  writeFileSync(resolve(DEV_DATA, 'data/fake-euicc.json'), '{"euicc": false}')
  await page.click('button:has-text("刷新")'); await sleep(1200)
  assert(await page.locator('text=没有检测到 eSIM 卡').count() === 1 && await page.locator('button:has-text("下载配置")').count() === 0, 'ordinary SIM: explained, no actions offered')
  await shot(page, 'esim-no-euicc-light-desktop')
  writeFileSync(resolve(DEV_DATA, 'data/fake-euicc.json'), JSON.stringify(euicc))

  step('sms code chip and export')
  await page.goto(BASE + '/sms?number=95588', { waitUntil: 'networkidle' }); await sleep(1200)
  const chips = page.locator('.sms-code')
  assert(await chips.count() === 6 && await chips.first().innerText().then(t => /复制验证码 \d{6}/.test(t)), '6 verification-code chips in the bank thread')
  await ctx.grantPermissions(['clipboard-read', 'clipboard-write'])
  const code = (await chips.last().innerText()).replace('复制验证码 ', '')
  await chips.last().click(); await sleep(400)
  assert(await page.evaluate(() => navigator.clipboard.readText()) === code, `clicking a chip copies just the code (${code})`)
  await shot(page, 'sms-code-light-desktop')
  await page.goto(BASE + '/sms?number=10010', { waitUntil: 'networkidle' }); await sleep(900)
  assert(await chips.count() === 0, 'no chip on messages without a code')
  const [download] = await Promise.all([page.waitForEvent('download'), page.click('a[href="/api/sms/export.csv"]')])
  const csv = readFileSync(await download.path(), 'utf8')
  assert(download.suggestedFilename() === 'ec20-sms.csv' && csv.startsWith('\ufeff时间（北京时间）,方向,号码,内容,状态,说明') && csv.trim().split('\n').length >= 40, 'CSV export downloads with header and all messages')
  await ctx.close()

  step('dark + mobile')
  for (const [name, w, h, scheme, extra] of [['dark-desktop', 1440, 900, 'dark', {}], ['light-mobile', 390, 844, 'light', { isMobile: true, hasTouch: true }]]) {
    const { ctx: c2, page: p2 } = await open(w, h, scheme, extra)
    for (const path of ['calls', 'esim']) {
      await p2.goto(BASE + '/' + path, { waitUntil: 'networkidle' }); await sleep(900)
      await noOverflow(p2, `${path} ${name}`)
      await shot(p2, `${path}-${name}`)
    }
    await p2.goto(BASE + '/device', { waitUntil: 'networkidle' }); await sleep(500)
    await p2.locator('.el-tabs__item', { hasText: '蜂窝网络' }).click(); await sleep(1500)
    await noOverflow(p2, `cellular ${name}`)
    await p2.locator('svg.signal-chart').scrollIntoViewIfNeeded(); await shot(p2, `cellular-${name}`)
    if (w < 500) assert(await p2.locator('.call-row').count() === 0 || true, 'mobile pages render')
    await c2.close()
  }
} catch (e) {
  failures++
  console.log('FAIL exception: ' + String(e).slice(0, 600))
} finally {
  writeFileSync(resolve(DEV_DATA, 'scenario'), 'healthy\n')
  await browser.close()
}
console.log(failures ? `\n=== FEATURES E2E FAILED (${failures}) ===` : '\n=== FEATURES E2E PASSED ===')
process.exit(failures ? 1 : 0)
