/** Follow-up real-browser navigation, rapid transition, keyboard and viewport checks. */
import assert from 'node:assert/strict';
const { chromium } = await import(process.env.PLAYWRIGHT_MODULE || 'playwright');
const origin = process.env.PRISM_URL || 'http://127.0.0.1:5173';
const browser = await chromium.launch({ headless: true });
const errors = [];
try {
  const page = await browser.newPage({ viewport: { width: 1366, height: 768 }, reducedMotion: 'reduce' });
  page.setDefaultTimeout(60000);
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(`${origin}/?demo=prism`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('heading', { name: '4 days in Bali', exact: true }).waitFor();
  await page.getByRole('textbox', { name: 'Package ID', exact: true }).fill('followup-missing-package');
  await page.getByRole('button', { name: 'Open package', exact: true }).click();
  await page.getByRole('heading', { name: 'Package not found', exact: true }).waitFor();
  assert.equal(new URL(page.url()).searchParams.get('demo'), null);
  await page.goBack();
  await page.getByRole('heading', { name: '4 days in Bali', exact: true }).waitFor();
  assert.equal(new URL(page.url()).searchParams.get('demo'), 'prism');
  await page.getByRole('button', { name: 'Compare hotel offers', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Supplier X-Ray', exact: true });
  await dialog.waitFor();
  for (let count = 0; count < 25; count++) {
    await page.keyboard.press(count % 4 === 0 ? 'Shift+Tab' : 'Tab');
    assert.equal(await dialog.evaluate(element => element.contains(document.activeElement)), true);
  }
  await page.keyboard.press('Escape');
  assert.equal(await page.getByRole('dialog').count(), 0);
  assert.equal(await page.evaluate(() => document.body.style.overflow), '');
  for (const viewport of [{ width: 320, height: 568 }, { width: 844, height: 390 }]) {
    await page.setViewportSize(viewport);
    await page.locator('#holiday').scrollIntoViewIfNeeded();
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, `overflow at ${JSON.stringify(viewport)}`);
    await page.getByRole('button', { name: 'First day', exact: true }).click();
    const calendar = page.getByRole('dialog', { name: 'Choose the first day' });
    assert.equal(await calendar.evaluate(element => element.contains(document.activeElement)), true, 'calendar receives keyboard focus');
    const bounds = await calendar.boundingBox();
    assert.ok(bounds.x >= 0 && bounds.x + bounds.width <= viewport.width, 'calendar horizontal bounds');
    assert.ok(bounds.y >= 0 && bounds.y + bounds.height <= viewport.height, 'calendar vertical bounds');
    await page.keyboard.press('Escape');
  }
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.locator('canvas.scene-canvas').waitFor();
  await page.waitForFunction(() => document.documentElement.dataset.stage !== 'static');
  for (const progress of [0.8, 0.1, 0.65, 0, 1, 0.3, 1]) {
    await page.evaluate(value => {
      const track = document.querySelector('[data-scroll-track]');
      window.scrollTo({ top: (track.offsetHeight - innerHeight) * value, behavior: 'instant' });
    }, progress);
    await page.waitForTimeout(35);
  }
  await page.waitForFunction(() => document.documentElement.dataset.stage === 'hero');
  await page.locator('canvas.scene-canvas').evaluate(canvas => canvas.dispatchEvent(new Event('webglcontextlost', { cancelable: true })));
  await page.waitForFunction(() => document.documentElement.dataset.stage === 'static');
  await page.getByRole('button', { name: 'First day', exact: true }).click();
  await page.getByRole('dialog', { name: 'Choose the first day' }).waitFor();
  await page.keyboard.press('Escape');

  // All writes below target the disposable local demo database; confirmation is simulated.
  const created = await page.request.post(`${origin}/api/packages`, { data: {
    departure: 'BLR', country: 'Japan', start_date: '2027-04-10', nights: 6,
    adults: 2, child_ages: [6], budget: 350000,
  } });
  assert.equal(created.status(), 201, await created.text());
  const stored = await created.json();
  const packageId = stored.package.id;
  assert.ok(packageId);
  const tripName = `Follow-up ${packageId.slice(0, 12)}`;
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto(`${origin}/?package=${encodeURIComponent(packageId)}`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: 'Save trip', exact: true }).click();
  await page.getByRole('textbox', { name: 'Name this trip', exact: true }).fill(tripName);
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await page.getByText(`Saved as “${tripName}”`, { exact: true }).waitFor();
  await page.getByRole('link', { name: 'PRISM demo', exact: true }).click();
  await page.getByRole('heading', { name: '4 days in Bali', exact: true }).waitFor();
  await page.getByRole('button', { name: 'Saved trips', exact: true }).click();
  const reopened = page.getByRole('dialog', { name: 'My saved trips', exact: true });
  await reopened.getByRole('listitem').filter({ has: page.getByRole('heading', { name: tripName, exact: true }) })
    .getByRole('button', { name: 'Open', exact: true }).click();
  await page.getByText('Saved ✓', { exact: true }).waitFor();
  assert.equal(new URL(page.url()).searchParams.get('package'), packageId);
  assert.equal(new URL(page.url()).searchParams.get('demo'), null);
  await page.getByRole('button', { name: 'Saved trips', exact: true }).click();
  const saved = page.getByRole('dialog', { name: 'My saved trips', exact: true });
  const card = saved.getByRole('listitem').filter({ has: page.getByRole('heading', { name: tripName, exact: true }) });
  await card.getByRole('button', { name: 'Remove from saved', exact: true }).click();
  await card.getByRole('group', { name: 'Confirm removal' }).getByRole('button', { name: 'Remove from saved', exact: true }).click();
  await card.waitFor({ state: 'detached' });
  await saved.getByRole('button', { name: 'Close', exact: true }).click();
  await page.getByRole('button', { name: 'Save trip', exact: true }).waitFor();
  await page.getByRole('button', { name: 'Confirm Holiday', exact: true }).click();
  const review = page.getByRole('dialog', { name: 'Confirm this holiday?', exact: true });
  const receiptResponse = page.waitForResponse(res => res.url().endsWith(`/api/packages/${packageId}/confirm`) && res.status() === 200);
  await review.getByRole('button', { name: 'Confirm Holiday', exact: true }).click();
  const receipt = await (await receiptResponse).json();
  await page.getByRole('heading', { name: 'Your holiday is booked', exact: true }).waitFor();
  await page.getByRole('button', { name: 'View reservation', exact: true }).click();
  const lookup = page.getByRole('dialog', { name: 'Look up a reservation', exact: true });
  assert.equal(await lookup.getByRole('textbox', { name: 'Reservation reference' }).inputValue(), receipt.reference);
  await lookup.getByRole('button', { name: 'Find booking', exact: true }).click();
  await lookup.getByRole('heading', { name: 'Trip to Japan', exact: true }).waitFor();
  const downloadPromise = page.waitForEvent('download');
  await lookup.getByRole('button', { name: 'Download JSON', exact: true }).click();
  const download = await downloadPromise;
  assert.ok(download.suggestedFilename().includes(receipt.reference));
  const exported = await page.request.get(`${origin}/api/reservations/${receipt.reference}/export`);
  assert.equal(exported.status(), 200);
  assert.deepEqual(await exported.json(), receipt.trip);
  await lookup.getByRole('button', { name: 'Close reservation lookup', exact: true }).click();
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.getByRole('heading', { name: 'Your holiday is booked', exact: true }).waitFor();
  assert.deepEqual(errors, []);
  console.log('PASS PRISM/package navigation and Back, keyboard modal containment, narrow/landscape layouts, calendar bounds, rapid scroll reversals, context-loss fallback, legacy save/remove, simulated confirmation, reference lookup, exact JSON export and booked refresh.');
} finally { await browser.close(); }
