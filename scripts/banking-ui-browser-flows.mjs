#!/usr/bin/env node
/** Banking UI flows (#6) against local :3002 with stubbed reconcile. */
import { chromium } from 'playwright'
import fs from 'node:fs'
import path from 'node:path'

const base = process.argv.includes('--base') ? process.argv[process.argv.indexOf('--base') + 1] : 'http://localhost:3002'
const outDir =
  process.env.FLOW_SHOTS ||
  path.join(process.env.HOME, 'personal/projects/budgethq-ui-screenshots/feature-banking-ui-cleanup/flows')

async function login(page) {
  await page.goto('/login')
  await page.getByLabel('Username', { exact: true }).fill('banking-ui-test')
  await page.getByLabel('Password', { exact: true }).fill('banking-ui-test-password')
  await page.getByRole('button', { name: /sign in/i }).click()
  await page.waitForURL((url) => !url.pathname.includes('/login'))
}

async function budgetTotals(page) {
  return page.evaluate(async () => {
    const res = await fetch('/api/budget/default_user?year=2027&month=1', { credentials: 'include' })
    const body = await res.json()
    return body?.totals?.spent ?? body?.left_to_spend
  })
}

async function main() {
  fs.mkdirSync(outDir, { recursive: true })
  const browser = await chromium.launch()
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 }, baseURL: base })

  await page.route('**/api/investec/reconcile**', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        in_sync: false,
        feed_count: 2,
        db_count: 1,
        missing_from_budgethq: [
          {
            description: 'STUB MISMATCH',
            amount: 12,
            transaction_type: 'DEBIT',
            transaction_date: '2027-01-01',
          },
        ],
        extra_in_budgethq: [],
        ambiguous_matches: [],
        ambiguous_payments: [],
        accounts_without_type: [],
      }),
    })
  })

  await login(page)
  const spentBefore = await budgetTotals(page)

  await page.goto('/investec/accounts')
  await page.getByRole('button', { name: /read-only compare with investec/i }).click()
  await page.getByRole('button', { name: /last 30 days/i }).click()
  await page.getByRole('button', { name: /^check$/i }).click()
  await page.getByText('Does not match', { exact: true }).first().waitFor({ timeout: 15000 })
  await page.screenshot({ path: path.join(outDir, 'sync-check-problem-1280.png'), fullPage: true })
  await page.getByRole('button', { name: /dismiss sync check results/i }).click()

  await page.route('**/api/investec/reconcile**', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        in_sync: true,
        feed_count: 4,
        db_count: 4,
        missing_from_budgethq: [],
        extra_in_budgethq: [],
        ambiguous_matches: [],
        ambiguous_payments: [],
        accounts_without_type: [],
      }),
    })
  })
  await page.getByRole('button', { name: /^check$/i }).click()
  await page.getByText('In sync', { exact: true }).first().waitFor({ timeout: 15000 })
  await page.screenshot({ path: path.join(outDir, 'sync-check-clean-1280.png'), fullPage: true })

  await page.goto('/investec/transactions')
  await page.screenshot({ path: path.join(outDir, 'pending-list-1280.png'), fullPage: true })

  const reviewBtn = page.getByRole('button', { name: /review hidden|possible duplicates/i })
  if (await reviewBtn.isVisible()) {
    await reviewBtn.click()
    await page.screenshot({ path: path.join(outDir, 'hidden-review-1280.png'), fullPage: true })
    const keepHidden = page.getByRole('button', { name: /keep all hidden|keep hidden/i }).first()
    if (await keepHidden.isVisible()) await keepHidden.click()
  }

  const spentAfter = await budgetTotals(page)
  fs.writeFileSync(
    path.join(outDir, 'budget-totals.json'),
    JSON.stringify({ spentBefore, spentAfter, unchanged: spentBefore === spentAfter }, null, 2),
  )

  await page.goto('/investec/transactions')
  await page.getByRole('button', { name: /split trolley shop/i }).first().click({ timeout: 10000 }).catch(() => {})
  const split = page.getByRole('button', { name: /^split$/i })
  if (await split.isVisible()) {
    await split.click()
    await page.getByLabel('Split category 1').waitFor({ timeout: 5000 })
    await page.screenshot({ path: path.join(outDir, 'txn-dialog-split-empty-1280.png'), fullPage: false })
  }

  await browser.close()
  console.log(`Flow screenshots in ${outDir}`)
}

main().catch((e) => {
  console.error(e)
  process.exit(1)
})