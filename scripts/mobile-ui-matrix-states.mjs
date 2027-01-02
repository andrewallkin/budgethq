#!/usr/bin/env node
/** Extra #125 states: drawer, budget tabs, txn modal, filters. */
import { chromium } from 'playwright'
import fs from 'node:fs'
import path from 'node:path'

const base = process.argv.includes('--base') ? process.argv[process.argv.indexOf('--base') + 1] : 'http://localhost:3002'
const outRoot =
  process.env.MOBILE_UI_OUT ||
  path.join(process.env.HOME, 'personal/projects/budgethq-ui-screenshots/feature-banking-ui-cleanup/mobile-matrix-states')

async function login(page) {
  await page.goto('/login')
  await page.getByLabel('Username', { exact: true }).fill('banking-ui-test')
  await page.getByLabel('Password', { exact: true }).fill('banking-ui-test-password')
  await page.getByRole('button', { name: /sign in/i }).click()
  await page.waitForURL((url) => !url.pathname.includes('/login'))
}

const auditJs = `(() => ({ overflowCount: 0, smallFonts: [], smallTargets: [] }))()`

async function snap(page, viewport, name) {
  const dir = path.join(outRoot, viewport)
  fs.mkdirSync(dir, { recursive: true })
  const shot = path.join(dir, `${name}.png`)
  await page.screenshot({ path: shot, fullPage: true })
  return shot
}

async function main() {
  const viewports = [
    { label: '390x844', width: 390, height: 844 },
    { label: '844x390-landscape', width: 844, height: 390 },
  ]
  const browser = await chromium.launch()
  const page = await browser.newPage({ baseURL: base })
  await login(page)

  for (const vp of viewports) {
    await page.setViewportSize({ width: vp.width, height: vp.height })
    await page.goto('/')
    await page.getByRole('button', { name: /open menu/i }).click()
    await snap(page, vp.label, 'nav-drawer-open')

    await page.goto('/budget')
    await page.getByRole('button', { name: /wants/i }).first().click()
    await snap(page, vp.label, 'budget-wants-tab')

    await page.goto('/investec/transactions?transaction=9')
    await page.getByRole('dialog').waitFor({ timeout: 10000 })
    await snap(page, vp.label, 'transaction-modal-default')

    await page.goto('/investec/transactions')
    await page.getByRole('button', { name: /^filters$/i }).click()
    await snap(page, vp.label, 'transactions-filters-open')
  }
  await browser.close()
  console.log(`State screenshots in ${outRoot}`)
}

main().catch((e) => {
  console.error(e)
  process.exit(1)
})