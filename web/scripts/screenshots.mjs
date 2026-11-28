// EC20 Panel screenshot capture — playwright-core + installed Chrome.
// Env: E2E_BASE_URL (default http://127.0.0.1:4173), E2E_HOST_MAP, E2E_IGNORE_HTTPS_ERRORS=1, EC20_DEV_DATA
import { chromium } from 'playwright-core'
import { mkdirSync, writeFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const BASE = process.env.E2E_BASE_URL || 'http://127.0.0.1:4173'
const BASE_ORIGIN = new URL(BASE).origin
const HOST_MAP = process.env.E2E_HOST_MAP || ''
const IGNORE_HTTPS = process.env.E2E_IGNORE_HTTPS_ERRORS === '1'
const DEV_DATA = process.env.EC20_DEV_DATA || resolve(dirname(fileURLToPath(import.meta.url)), '../../backend/.devdata')
const SCENARIO = resolve(DEV_DATA, 'scenario')
const OUT = resolve(dirname(fileURLToPath(import.meta.url)), '../screenshots')
mkdirSync(OUT, { recursive: true })

const browser = await chromium.launch({
  channel: 'chrome', headless: true,
  args: HOST_MAP ? [`--host-resolver-rules=${HOST_MAP}`] : []
})
const sleep = (ms) => new Promise(r => setTimeout(r, ms))
const isLocal = (u) => { try { return new URL(u).origin === BASE_ORIGIN } catch { return true } }

async function newPage(width, height, theme, extra = {}) {
  const ctx = await browser.newContext({
    ignoreHTTPSErrors: IGNORE_HTTPS,
    viewport: { width, height },
    colorScheme: theme === 'dark' ? 'dark' : 'light',
    ...extra
  })
  const page = await ctx.newPage()
  page.on('request', (req) => { const u = req.url(); if (!u.startsWith('data:') && !u.startsWith('blob:') && !isLocal(u)) console.log('NONLOCAL', u) })
  page.on('console', (m) => { if (m.type() === 'error') console.log('CONSOLE', m.text().slice(0, 160)) })
  return { ctx, page }
}
async function shot(page, name) {
  await page.screenshot({ path: resolve(OUT, `${name}.png`) })
  console.log(`SHOT ${name}.png`)
}
async function domAudit(page, label) {
  const r = await page.evaluate(() => {
    const clipped = [], outside = []
    const vw = document.documentElement.clientWidth
    document.querySelectorAll('body *').forEach(el => {
      const cs = getComputedStyle(el)
      if (cs.overflow === 'hidden' || cs.overflowX === 'hidden' || cs.overflowY === 'hidden') {
        if (el.scrollWidth > el.clientWidth + 2 && el.clientWidth > 0) {
          const t = (el.textContent || '').trim().slice(0, 40)
          if (t) clipped.push(`${el.tagName}.${(el.className || '').toString().slice(0, 40)} "${t}"`)
        }
      }
      const rect = el.getBoundingClientRect()
      if (rect.width > 0 && rect.right > vw + 2) outside.push(`${el.tagName}.${(el.className || '').toString().slice(0, 40)} right=${Math.round(rect.right)}`)
    })
    // table rows whose action buttons wrap to >1 line at 1440
    const wrapped = []
    if (vw >= 1300) {
      document.querySelectorAll('.el-table__row, tr').forEach(row => {
        const btns = row.querySelectorAll('button, .el-button')
        if (btns.length >= 3) {
          const tops = new Set([...btns].map(b => Math.round(b.getBoundingClientRect().top)))
          if (tops.size > 1) wrapped.push((row.textContent || '').trim().slice(0, 40))
        }
      })
    }
    return { clipped: clipped.slice(0, 10), outside: outside.slice(0, 10), wrapped: wrapped.slice(0, 5) }
  })
  const flag = (r.clipped.length || r.outside.length || r.wrapped.length) ? 'ISSUES' : 'ok'
  console.log(`AUDIT ${label}: ${flag} clipped=${r.clipped.length} outside=${r.outside.length} wrappedRows=${r.wrapped.length}`)
  for (const c of r.clipped) console.log(`  clipped: ${c}`)
  for (const o of r.outside) console.log(`  outside: ${o}`)
  for (const w of r.wrapped) console.log(`  wrapped-row: ${w}`)
}
async function login(page) {
  await page.goto(BASE + '/login', { waitUntil: 'networkidle' })
  await page.evaluate(() => localStorage.setItem('theme', 'light'))
  await page.fill('input[placeholder="用户名"]', 'admin')
  await page.fill('input[placeholder="密码"]', 'ec20-dev-password')
  await page.click('button[type="submit"]')
  await page.waitForURL(BASE + '/', { timeout: 10000 })
}
async function setScenario(s) {
  writeFileSync(SCENARIO, s)
  await sleep(4500)
}
async function setTheme(page, theme) {
  await page.evaluate((t) => {
    localStorage.setItem('theme', t)
    document.documentElement.classList.toggle('dark', t === 'dark')
  }, theme)
  await sleep(300)
}

const SCREENS = [
  ['dashboard', '/'], ['device', '/device'], ['extensions', '/extensions'],
  ['sms', '/sms'], ['incidents', '/incidents'], ['settings', '/settings']
]

// ---- desktop 1440x900, light + dark ----
for (const theme of ['light', 'dark']) {
  const { ctx, page } = await newPage(1440, 900, theme)
  await login(page)
  await setTheme(page, theme)
  for (const [name, path] of SCREENS) {
    await page.goto(BASE + path, { waitUntil: 'networkidle' }); await sleep(1600)
    await shot(page, `${name}-${theme}-desktop`)
    if (theme === 'light') {
      await domAudit(page, `desktop/${name}`)
      if (name === 'sms') {
        const op = await page.locator('.sms-msg-delete').first().evaluate(el => getComputedStyle(el).opacity).catch(() => 'n/a')
        console.log('AUDIT sms-delete-opacity desktop(not hovered):', op)
      }
      if (name === 'dashboard') globalThis.__enabledBtn = await page.evaluate(() => {
        const b = [...document.querySelectorAll('button')].find(x => x.textContent.includes('检查并修复') && !x.disabled)
        if (!b) return null
        const cs = getComputedStyle(b)
        return { opacity: cs.opacity, bg: cs.backgroundColor }
      })
    }
  }
  await ctx.close()
}

// login screens from signed-out contexts
for (const theme of ['light', 'dark']) {
  const { ctx, page } = await newPage(1440, 900, theme)
  await page.goto(BASE + '/login', { waitUntil: 'networkidle' }); await sleep(800)
  await shot(page, `login-${theme}-desktop`)
  await ctx.close()
}
{
  const { ctx, page } = await newPage(1440, 900, 'light')
  await page.goto(BASE + '/login', { waitUntil: 'networkidle' }); await sleep(600)
  await page.fill('input[placeholder="用户名"]', 'admin')
  await page.fill('input[placeholder="密码"]', 'wrong-password')
  await page.click('button[type="submit"]'); await sleep(1200)
  await shot(page, 'login-error-light-desktop')
  // dark sms delete confirm
  {
    const { ctx, page } = await newPage(1440, 900, 'dark')
    await login(page); await setTheme(page, 'dark')
    await page.goto(BASE + '/sms', { waitUntil: 'networkidle' }); await sleep(1500)
    const t = page.locator('div.cursor-pointer:visible').filter({ hasText: /\d{5,}/ }).first()
    if (await t.count()) {
      await t.click(); await sleep(1200)
      await page.locator('button[aria-label="删除会话"], button:has-text("删除会话")').first().click(); await sleep(700)
      await shot(page, 'sms-delete-thread-confirm-dark-desktop')
    }
    await ctx.close()
  }
  await ctx.close()
}

// ---- desktop light extra states ----
{
  const { ctx, page } = await newPage(1440, 900, 'light')
  await login(page)
  await setTheme(page, 'light')
  await page.goto(BASE + '/', { waitUntil: 'networkidle' }); await sleep(1800)

  await setScenario('call'); await page.reload({ waitUntil: 'networkidle' }); await sleep(2000)
  await shot(page, 'dashboard-light-desktop-call')
  await setScenario('unregistered'); await page.reload({ waitUntil: 'networkidle' }); await sleep(2000)
  await shot(page, 'dashboard-light-desktop-unregistered')
  await setScenario('offline'); await page.reload({ waitUntil: 'networkidle' }); await sleep(3000)
  await shot(page, 'dashboard-light-desktop-offline')
  await setScenario('healthy'); await sleep(4500)

  // device tab screenshots (overview already covered; health/repair/raw)
  await page.goto(BASE + '/device', { waitUntil: 'networkidle' }); await sleep(1800)
  await page.click('.el-tabs__item:has-text("健康检查")'); await sleep(800)
  await shot(page, 'device-health-light-desktop')
  await page.click('.el-tabs__item:has-text("维护")'); await sleep(800)
  await shot(page, 'device-repair-light-desktop')
  await page.click('.el-tabs__item:has-text("原始输出")'); await sleep(800)
  await page.click('button:has-text("加载")'); await sleep(1200)
  await shot(page, 'device-raw-light-desktop')

  // extensions in call scenario
  await setScenario('call'); await sleep(4500)
  await page.goto(BASE + '/extensions', { waitUntil: 'networkidle' }); await sleep(1800)
  await shot(page, 'extensions-light-desktop-call')
  await setScenario('healthy'); await sleep(4500)

  // disabled-button contrast audit (offline shot taken earlier)
  const disabledBtn = await page.evaluate(() => null) // placeholder replaced below
  // contrast: compare healthy enabled vs offline disabled computed styles
  await setScenario('offline'); await sleep(4500)
  await page.goto(BASE + '/', { waitUntil: 'networkidle' }); await sleep(2500)
  const offBtn = await page.evaluate(() => {
    const b = [...document.querySelectorAll('button')].find(x => x.textContent.includes('检查并修复'))
    if (!b) return null
    const cs = getComputedStyle(b)
    return { disabled: b.disabled || b.classList.contains('is-disabled'), opacity: cs.opacity, bg: cs.backgroundColor }
  })
  await setScenario('healthy'); await sleep(4500)
  const enBtn = globalThis.__enabledBtn
  const contrastOK = offBtn && enBtn && (parseFloat(offBtn.opacity) < parseFloat(enBtn.opacity) - 0.05 || offBtn.bg !== enBtn.bg)
  console.log(`AUDIT button-contrast: ${contrastOK ? 'ok' : 'FAIL'} enabled=${JSON.stringify(enBtn)} disabled=${JSON.stringify(offBtn)}`)
  if (!contrastOK) console.log('AUDIT-FINDING disabled button not visually distinct')

  // extension dialogs
  await page.goto(BASE + '/extensions', { waitUntil: 'networkidle' }); await sleep(1500)
  await page.click('button:has-text("新增分机")'); await sleep(600)
  await shot(page, 'extension-edit-dialog-light-desktop')
  await page.keyboard.press('Escape'); await sleep(400)
  const row = page.locator('tr', { hasText: '1001' }).first()
  if (await row.count()) {
    await row.locator('button:has-text("连接参数")').click(); await sleep(1200)
    await shot(page, 'extension-secret-dialog-light-desktop')
    await page.keyboard.press('Escape'); await sleep(400)
  }

  // new sms dialog
  await page.goto(BASE + '/sms', { waitUntil: 'networkidle' }); await sleep(1500)
  await page.click('button:has-text("新建短信")'); await sleep(600)
  await shot(page, 'sms-new-dialog-light-desktop')
  await page.keyboard.press('Escape'); await sleep(400)
  // sms delete: hover last message to reveal per-message delete
  const firstT = page.locator('div.px-3.py-2\\.5.cursor-pointer:visible, div.cursor-pointer:visible').filter({ hasText: /\d{5,}/ }).first()
  if (await firstT.count()) {
    await firstT.click(); await sleep(1200)
    const lastMsg = page.locator('.sms-msg').last()
    if (await lastMsg.count()) {
      await lastMsg.hover(); await sleep(400)
      await shot(page, 'sms-delete-hover-light-desktop')
      // 删除会话 confirm dialog
      await page.locator('button[aria-label="删除会话"], button:has-text("删除会话")').first().click(); await sleep(700)
      await shot(page, 'sms-delete-thread-confirm-light-desktop')
      await page.keyboard.press('Escape'); await sleep(400)
    }
  }

  // reboot confirmation
  await page.goto(BASE + '/', { waitUntil: 'networkidle' }); await sleep(1800)
  const rebootBtn = page.locator('button:has-text("重启 EC20 模块")').first()
  if (await rebootBtn.count()) { await rebootBtn.click(); await sleep(700); await shot(page, 'dashboard-reboot-confirm-light-desktop') }
  await page.keyboard.press('Escape'); await sleep(300)

  // expanded incident row
  await page.goto(BASE + '/incidents', { waitUntil: 'networkidle' }); await sleep(1500)
  const incRow = page.locator('.el-table__row').first()
  if (await incRow.count()) { await incRow.click(); await sleep(800); await shot(page, 'incidents-expanded-light-desktop') }

  // settings bark card with two targets — ensure at least 2 exist; add if needed via UI
  await page.goto(BASE + '/settings', { waitUntil: 'networkidle' }); await sleep(1500)
  const addBtn = page.locator('button:has-text("添加 Bark 地址")')
  const targetRows = page.locator('.ui-panel-muted input[placeholder*="api.day.app"]')
  const have = await targetRows.count()
  if (have < 2 && await addBtn.count()) {
    for (let i = have; i < 2; i++) {
      await addBtn.click(); await sleep(300)
      await page.locator('.ui-panel-muted input[placeholder*="名称"]').last().fill('截图 ' + (i + 1))
      await page.locator('.ui-panel-muted input[placeholder*="api.day.app"]').last().fill('https://api.day.app/shot-key-' + (i + 1) + '-abcdefghij')
    }
    await page.click('button:has-text("保存")'); await sleep(1200)
  }
  await shot(page, 'settings-bark-light-desktop')
  await ctx.close()
}

// ---- mobile 390x844, light ----
for (const [name, path] of [...SCREENS, ['login', '/login']]) {
  const { ctx, page } = await newPage(390, 844, 'light')
  await login(page)
  await setTheme(page, 'light')
  if (name === 'login') {
    // signed-out context for login shots
    await ctx.close()
    const fresh = await newPage(390, 844, 'light')
    await fresh.page.goto(BASE + '/login', { waitUntil: 'networkidle' }); await sleep(700)
    await shot(fresh.page, `${name}-light-mobile`)
    await fresh.ctx.close()
    continue
  }
  await page.goto(BASE + path, { waitUntil: 'networkidle' }); await sleep(1600)
  await shot(page, `${name}-light-mobile`)
  if (name !== 'login') await domAudit(page, `mobile/${name}`)
  if (name === 'sms') {
    // open first conversation
    const t = page.locator('div.px-3.py-2\\.5.cursor-pointer:visible, div.cursor-pointer:visible').filter({ hasText: /\d{5,}/ }).first()
    if (await t.count()) { await t.click(); await sleep(1000); await shot(page, 'sms-conversation-light-mobile') }
  }
  await ctx.close()
}
// mobile SMS conversation with touch context: delete controls always visible (hover: none)
{
  const { ctx, page } = await newPage(390, 844, 'light', { isMobile: true, hasTouch: true })
  await login(page)
  await page.goto(BASE + '/sms', { waitUntil: 'networkidle' }); await sleep(1800)
  if (!(await page.locator('.sms-msg').count())) {
    const t = page.locator('div.cursor-pointer:visible').filter({ hasText: /\d{5,}/ }).first()
    if (await t.count()) { await t.click(); await sleep(1200) }
  }
  await page.locator('.sms-msg').first().waitFor({ timeout: 10000 }).catch(() => {})
  const op = await page.locator('.sms-msg-delete').first().evaluate(el => getComputedStyle(el).opacity).catch(() => 'n/a')
  console.log('AUDIT sms-delete-opacity mobile(touch):', op)
  if (op !== 'n/a') await shot(page, 'sms-conversation-delete-light-mobile')
  await ctx.close()
}

// mobile drawer open
{
  const { ctx, page } = await newPage(390, 844, 'light')
  await login(page)
  await page.goto(BASE + '/', { waitUntil: 'networkidle' }); await sleep(1500)
  await page.locator('.el-header button').first().click(); await sleep(700)
  await shot(page, 'dashboard-drawer-light-mobile')
  await ctx.close()
}

await browser.close()
console.log('SCREENSHOTS DONE ->', OUT)
