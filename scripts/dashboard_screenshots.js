#!/usr/bin/env node
/*
 * Screenshots of the dashboard for the README (docs/img/dashboard_*.png), in headless Chromium.
 *
 * Usage (from the repository root):
 *   uv run python examples/dashboard/seed_example_root.py --serve --port 8765 &   # demo root
 *   node scripts/dashboard_screenshots.js http://127.0.0.1:8765
 * Needs: npm install && npx playwright install chromium   in legacy/rf-lab
 *        (or PLAYWRIGHT_MODULE=/path/to/node_modules/playwright for an install elsewhere)
 */
'use strict';
const path = require('path');

const ROOT = path.resolve(__dirname, '..');
const { chromium } = require(
  process.env.PLAYWRIGHT_MODULE || path.join(ROOT, 'legacy', 'rf-lab', 'node_modules', 'playwright'));
const OUT = path.join(ROOT, 'docs', 'img');
const BASE = process.argv[2] || 'http://127.0.0.1:8765';

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, colorScheme: 'light' });
  const shot = async (name, opts = {}) => {
    const file = path.join(OUT, `dashboard_${name}.png`);
    // the demo root is a temp folder: mask its path in the footer
    await page.screenshot({ path: file, fullPage: true, mask: [page.locator('footer code')], ...opts });
    console.log(`Wrote ${path.relative(ROOT, file)}`);
  };

  // analyze: the LTE form (tech-specific options, required marks), operator remembered
  await page.goto(`${BASE}/analyze?tech=lte`);
  await page.fill('#f-operator', 'example');
  await page.fill('#f-dut', 'Specter sensor (example)');
  await shot('analyze');

  // run: the failing CBRS Category A gateway
  await page.goto(`${BASE}/history?tech=cbrs&verdict=FAIL`);
  await page.click('table.grid tbody a');
  await page.waitForSelector('img.plot');
  await shot('run');

  await page.goto(`${BASE}/history`);
  await shot('history');

  // reports: the example report, shown inline
  await page.goto(`${BASE}/reports`);
  await page.click('table.grid tbody a');
  await page.waitForSelector('iframe.report');
  await page.waitForTimeout(500);
  await shot('reports', { fullPage: false });

  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
