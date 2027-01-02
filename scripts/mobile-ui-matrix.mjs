#!/usr/bin/env node
/**
 * Mobile UI audit for issue #125 — run against local banking-ui-test (port 3002).
 * Usage: node scripts/mobile-ui-matrix.mjs [--base http://localhost:3002]
 * Screenshots and report go to $MOBILE_UI_OUT (default: ~/budgethq-ui-screenshots/mobile-matrix).
 */
import { chromium, devices } from 'playwright'
import fs from 'node:fs'
import path from 'node:path'

const base = process.argv.includes('--base')
  ? process.argv[process.argv.indexOf('--base') + 1]
  : 'http://localhost:3002'
const outRoot = process.env.MOBILE_UI_OUT || path.join(process.env.HOME, 'budgethq-ui-screenshots', 'mobile-matrix')

const viewports = [
  { label: '360x800', width: 360, height: 800 },
  { label: '390x844', width: 390, height: 844 },
  { label: '430x932', width: 430, height: 932 },
  { label: '844x390-landscape', width: 844, height: 390 },
]

const routes = [
  { path: '/login', auth: false },
  { path: '/register', auth: false },
  { path: '/', auth: true },
  { path: '/budget', auth: true },
  { path: '/salary', auth: true },
  { path: '/investments', auth: true },
  { path: '/investments/calculator', auth: true },
  { path: '/investments/sheets/tfsa', auth: true },
  { path: '/investments/ra', auth: true },
  { path: '/investments/ra/calculator', auth: true },
  { path: '/emergency-savings', auth: true },
  { path: '/investec', auth: true },
  { path: '/investec/accounts', auth: true },
  { path: '/investec/transactions', auth: true },
  { path: '/investec/rules', auth: true },
  { path: '/investec/budget-analysis', auth: true },
  { path: '/category-guide', auth: true },
  { path: '/settings', auth: true },
]

const auditJs = `(() => {
  const doc = document.documentElement
  const docOverflowX = getComputedStyle(doc).overflowX
  const main = document.querySelector('main') || document.querySelector('[role="main"]')
  const mainOverflowX = main ? getComputedStyle(main).overflowX : null
  const vw = document.documentElement.clientWidth
  const offenders = []
  const walk = (el) => {
    const r = el.getBoundingClientRect()
    if (r.width < 2 || r.height < 2) return
    if (r.right > vw + 1 && !el.closest('[data-allow-overflow]')) {
      const scroller = el.closest('[class*="overflow-x"], [class*="overflow-auto"], [class*="overflow-scroll"]')
      if (!scroller || scroller.scrollWidth <= scroller.clientWidth + 1) {
        offenders.push({
          tag: el.tagName.toLowerCase(),
          className: String(el.className || '').slice(0, 80),
          right: Math.round(r.right),
          vw,
        })
      }
    }
    for (const child of el.children) walk(child)
  }
  walk(document.body)
  const smallFonts = []
  document.querySelectorAll('input, textarea, select').forEach((el) => {
    const fs = parseFloat(getComputedStyle(el).fontSize)
    if (fs > 0 && fs < 16) smallFonts.push({ tag: el.tagName, fs })
  })
  const smallTargets = []
  document.querySelectorAll('button, a, [role="button"], input[type="checkbox"], input[type="radio"]').forEach((el) => {
    const r = el.getBoundingClientRect()
    if (r.width > 0 && r.height > 0 && (r.width < 44 || r.height < 44)) {
      const label = el.getAttribute('aria-label') || el.textContent?.trim().slice(0, 40) || ''
      smallTargets.push({ w: Math.round(r.width), h: Math.round(r.height), label })
    }
  })
  return {
    docOverflowX,
    mainOverflowX,
    overflowCount: offenders.length,
    offenders: offenders.slice(0, 8),
    smallFonts: smallFonts.slice(0, 8),
    smallTargets: smallTargets.slice(0, 12),
  }
})()`

async function ensureLoggedIn(page) {
  if (!page.url().includes('/login')) return
  await page.getByLabel('Username', { exact: true }).fill('banking-ui-test')
  await page.getByLabel('Password', { exact: true }).fill('banking-ui-test-password')
  await page.getByRole('button', { name: /sign in|log in/i }).click()
  await page.waitForURL((url) => !url.pathname.includes('/login'), { timeout: 20000 })
}

async function main() {
  fs.mkdirSync(outRoot, { recursive: true })
  const browser = await chromium.launch()
  const context = await browser.newContext({ ...devices['Pixel 5'], baseURL: base })
  const page = await context.newPage()

  const rows = []
  for (const vp of viewports) {
    await page.setViewportSize({ width: vp.width, height: vp.height })
    for (const route of routes) {
      if (!route.auth) {
        await context.clearCookies()
        await page.goto(route.path)
      } else {
        await page.goto('/login')
        await ensureLoggedIn(page)
        await page.goto(route.path)
        await page.waitForLoadState('networkidle', { timeout: 15000 }).catch(() => {})
      }
      const audit = await page.evaluate(auditJs)
      const slug = route.path.replace(/\//g, '_').replace(/^_/, '') || 'root'
      const shot = path.join(outRoot, vp.label, `${slug}.png`)
      fs.mkdirSync(path.dirname(shot), { recursive: true })
      await page.screenshot({ path: shot, fullPage: true })
      rows.push({ viewport: vp.label, route: route.path, shot, ...audit })
      process.stdout.write(`${vp.label} ${route.path} overflow=${audit.overflowCount} fonts=${audit.smallFonts.length} taps=${audit.smallTargets.length}\n`)
    }
  }

  fs.writeFileSync(path.join(outRoot, 'report.json'), JSON.stringify(rows, null, 2))
  await browser.close()
  console.log(`Wrote ${rows.length} rows to ${path.join(outRoot, 'report.json')}`)
}

main().catch((err) => {
  console.error(err)
  process.exit(1)
})