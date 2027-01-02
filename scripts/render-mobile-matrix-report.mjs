#!/usr/bin/env node
import fs from 'node:fs'
import path from 'node:path'

const reportPath =
  process.argv[2] ||
  path.join(
    process.env.HOME,
    'personal/projects/budgethq-ui-screenshots/feature-banking-ui-cleanup/mobile-matrix/report.json',
  )
const outPath = process.argv[3] || path.join(path.dirname(reportPath), 'MATRIX.md')

const rows = JSON.parse(fs.readFileSync(reportPath, 'utf8'))
let md = '# Mobile matrix (#125)\n\n| Viewport | Route | Overflow | Fonts<16px | Taps<44px | Fixed |\n|---|---|---:|---:|---:|---|\n'
for (const row of rows) {
  const fixed =
    row.overflowCount === 0 && row.smallFonts.length === 0
      ? 'OK'
      : row.smallFonts.length
        ? `fonts: ${row.smallFonts.length}`
        : row.overflowCount
          ? `overflow: ${row.overflowCount}`
          : 'review taps'
  md += `| ${row.viewport} | ${row.route} | ${row.overflowCount} | ${row.smallFonts.length} | ${row.smallTargets.length} | ${fixed} |\n`
}
fs.writeFileSync(outPath, md)
console.log(`Wrote ${outPath}`)