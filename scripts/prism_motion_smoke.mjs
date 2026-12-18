/** Real normal-motion regression. Run against the app; optional PLAYWRIGHT_MODULE. */
import assert from 'node:assert/strict';
const { chromium } = await import(process.env.PLAYWRIGHT_MODULE || 'playwright');
const origin = process.env.PRISM_URL || 'http://127.0.0.1:5173';
const browser = await chromium.launch({ headless: true });
const page = await browser.newPage({ viewport: { width: 1366, height: 768 }, deviceScaleFactor: 2, reducedMotion: 'no-preference' });
page.setDefaultTimeout(60000);
const errors = [];
page.on('pageerror', (error) => errors.push(error.message));
const money = (value) => new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 }).format(value);
try {
  await page.goto(`${origin}/?demo=prism`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('heading', { name: '4 days in Bali', exact: true }).waitFor();
  await page.waitForFunction(() => document.documentElement.dataset.stage === 'cabin');
  assert.equal(await page.getByRole('button', { name: /Skip to planner/ }).isVisible(), true);
  const pixelCount = await page.locator('canvas.scene-canvas').evaluate((canvas) => canvas.width * canvas.height);
  assert.ok(pixelCount <= 2_003_000, `Unbounded GPU pixel count: ${pixelCount}`);
  for (const progress of [1, 0, 1]) {
    await page.evaluate((value) => {
      const track = document.querySelector('[data-scroll-track]');
      window.scrollTo({ top: (track.offsetHeight - innerHeight) * value, behavior: 'instant' });
    }, progress);
    await page.waitForFunction((stage) => document.documentElement.dataset.stage === stage, progress ? 'hero' : 'cabin');
  }
  await page.getByRole('button', { name: 'First day', exact: true }).click();
  await page.evaluate(() => window.scrollBy({ top: 10, behavior: 'instant' }));
  await page.getByRole('button', { name: '14 April 2027', exact: true }).click();
  assert.match(await page.getByRole('button', { name: 'First day', exact: true }).innerText(), /14 Apr 2027/);
  await page.locator('#holiday').scrollIntoViewIfNeeded();
  await page.getByRole('button', { name: 'Compare hotel offers', exact: true }).click();
  let dialog = page.getByRole('dialog', { name: 'Supplier X-Ray' });
  const change = dialog.getByRole('button', { name: /Preview hotel change:.*Maple/ }).first();
  await change.scrollIntoViewIfNeeded();
  const rectangle = await change.boundingBox();
  const response = page.waitForResponse((res) => res.url().endsWith('/api/prism/ripple') && res.status() === 200);
  await change.click();
  const impact = await (await response).json();
  assert.equal(impact.after.feasible, true);
  assert.equal(impact.delta.travel_minutes, 0, 'Same-property rate must retain route times');
  dialog = page.getByRole('dialog', { name: 'Ripple Preview' });
  await dialog.getByRole('region', { name: 'Trip impact' }).waitFor();
  const wave = page.locator('.prism-ripple-wave');
  // Catch the wave at result-ready, without a fabricated wait before starting it.
  assert.equal(await wave.evaluate((element) => getComputedStyle(element).pointerEvents), 'none');
  const center = await wave.locator('.prism-ripple-wave__origin').evaluate((element) => ({ x: Number.parseFloat(element.style.left), y: Number.parseFloat(element.style.top) }));
  assert.ok(Math.abs(center.x - rectangle.x - rectangle.width / 2) <= 2);
  assert.ok(Math.abs(center.y - rectangle.y - rectangle.height / 2) <= 2);
  await dialog.getByText('View detailed impact', { exact: true }).click();
  assert.equal(await dialog.getByRole('table', { name: 'Before and after' }).isVisible(), true);
  await dialog.getByRole('button', { name: 'Apply change', exact: true }).click();
  await page.waitForFunction(() => document.querySelectorAll('.prism-ripple-card').length > 0);
  assert.equal(await page.locator('.prism-event.prism-ripple-card').count(), 0, 'Unchanged activities must remain still');
  assert.equal(await page.locator('.prism-stay.prism-ripple-card').count(), 1);
  await page.waitForFunction((expected) => document.querySelector('.budget__total .prism-animated-metric')?.textContent === expected, money(impact.after.metrics.total));
  await page.waitForFunction(() => document.querySelectorAll('.prism-ripple-wave').length === 0);
  await page.waitForFunction(() => document.querySelectorAll('.prism-ripple-card').length === 0);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  assert.deepEqual(errors, []);
  console.log('PASS normal-motion cabin/hero/reverse transitions, bounded Retina GPU pixels, scroll-safe calendar, backend-driven origin/rings/counters, price-only highlights and cleanup.');
} finally {
  await browser.close();
}
