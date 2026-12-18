/** Run against the local app with PRISM_URL and, if needed, PLAYWRIGHT_MODULE. */
import assert from 'node:assert/strict';
import { mkdir, readFile } from 'node:fs/promises';
import { join } from 'node:path';

const { chromium } = await import(process.env.PLAYWRIGHT_MODULE || 'playwright');
const origin = process.env.PRISM_URL || 'http://127.0.0.1:5173';
const screenshotDir = process.env.PRISM_SCREENSHOT_DIR;
const inventory = JSON.parse(await readFile(new URL('../data/prism/bali.json', import.meta.url), 'utf8'));
const browser = await chromium.launch({ headless: true });
const rupees = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 });
const decimals = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 });
const missing = 'Not provided';
const hotelId = 'teak-ubud-direct-flex';
const cheaperId = 'fern-ubud-maple-saver';
const lockId = 'ubud-palace-entry';
const originalExperienceId = 'monkey-forest-gate';
const replacementId = 'monkey-forest-private';
const conflictId = 'uluwatu-sunset-bundle';

const amount = (value) => value == null ? missing : rupees.format(value);
const fit = (value) => value == null ? missing : `${decimals.format(value)} / 100`;
const duration = (value) => {
  if (value == null) return missing;
  const hours = Math.trunc(value / 60);
  const minutes = value % 60;
  return [hours && `${hours}h`, (minutes || !hours) && `${minutes}m`].filter(Boolean).join(' ');
};
const clock = (minutes) => [Math.trunc(minutes / 60), minutes % 60].map((unit) => String(unit).padStart(2, '0')).join(':');
const signed = (value, format, minus) => value == null ? missing
  : `${value < 0 ? minus : value > 0 ? '+' : ''}${format(Math.abs(value))}`;
const metricFields = [
  ['accommodation', 'Accommodation', amount, '-'],
  ['activities', 'Experiences', amount, '-'],
  ['transport', 'Ground transport', amount, '-'],
  ['total', 'Ground trip total', amount, '-'],
  ['travel_minutes', 'Estimated travel time', duration, '−'],
  ['fit_score', 'Preference fit', fit, '−', (value) => `${decimals.format(value)} pts`],
];
const button = (target, name) => target.getByRole('button', { name, exact: typeof name === 'string' });
const heading = (target, name) => target.getByRole('heading', { name, exact: true });
const groupFor = (data, kind, id) => data[`${kind}_groups`].find((group) => group.offers.some((offer) => offer.id === id));
const rawOffer = (kind, id) => inventory[kind === 'hotel' ? 'hotels' : 'experiences'].find((offer) => offer.id === id);
const activeIds = (plan) => [plan.selection.hotel_offer_id, ...plan.selection.experience_offer_ids];
const offerButton = (dialog, action, offer, kind) => button(dialog, `${action}: ${[
  offer.name, kind === 'hotel' && offer.room?.name, offer.supplier,
].filter(Boolean).join(' · ')}`);
const readRow = (table, label) => table.getByRole('rowheader', { name: label, exact: true }).locator('..').getByRole('cell').allTextContents();
const screenshot = (page, title) => screenshotDir && page.screenshot({ path: join(screenshotDir, `${title}.png`) });

async function api(page, path, method, action, status = 200) {
  const [response] = await Promise.all([
    page.waitForResponse((res) => new URL(res.url()).pathname === path && res.request().method() === method, { timeout: 60000 }),
    action(),
  ]);
  assert.equal(response.status(), status, `${method} ${path}`);
  return { data: await response.json(), body: response.request().postDataJSON() };
}

function fixturePrice(offer) {
  const prices = ['base_price', 'taxes', 'mandatory_fees'].map((key) => offer[key]);
  return prices.every(Number.isSafeInteger) ? Number(prices.reduce((sum, price) => sum + BigInt(price), 0n)) : null;
}

function verifyArithmetic(plan, prefs) {
  const hotel = rawOffer('hotel', plan.selection.hotel_offer_id);
  const nights = prefs.days - 1;
  const rooms = Math.ceil(prefs.adults / hotel.room.occupancy);
  const activities = plan.selection.experience_offer_ids.map((id) => rawOffer('experience', id));
  const events = plan.schedule.flatMap((day) => day.events);
  const cost = (items) => items.reduce((sum, item) => sum + BigInt(item), 0n);
  const accommodation = BigInt(fixturePrice(hotel)) * BigInt(nights * rooms);
  const experiences = cost(activities.map(fixturePrice)) * BigInt(prefs.adults);
  const transport = cost(events.map((event) => event.transport_cost));
  assert.equal(plan.metrics.accommodation, Number(accommodation));
  assert.equal(plan.metrics.activities, Number(experiences));
  assert.equal(plan.metrics.transport, Number(transport));
  assert.equal(plan.metrics.total, Number(accommodation + experiences + transport));
  assert.equal(plan.metrics.travel_minutes, events.reduce((sum, event) => sum + event.travel_minutes, 0));
}

async function verifyPlan(page, plan, prefs) {
  verifyArithmetic(plan, prefs);
  assert.equal(await page.locator('.budget__total > .prism-animated-metric').textContent(), amount(plan.metrics.total));
  const stay = page.locator('.prism-stay');
  assert.equal(await stay.locator('.day__title').textContent(), plan.hotel.name);
  assert.match(await stay.locator('.event__detail').textContent(), new RegExp(plan.hotel.supplier));
  const exactMetrics = await page.locator('.pkg__aside .rows').first().locator('dd').evaluateAll((cells) => cells.map((cell) =>
    (cell.querySelector(':scope > .prism-animated-metric') ?? cell).textContent));
  assert.deepEqual(exactMetrics, [amount(prefs.budget), amount(prefs.budget - plan.metrics.total),
    ...metricFields.filter(([key]) => key !== 'total').map(([key, , format]) => format(plan.metrics[key]))]);
  const days = page.locator('.days > .day');
  assert.equal(await days.count(), plan.schedule.length);
  for (const [index, day] of plan.schedule.entries()) {
    const displayedDay = days.nth(index);
    assert.equal(await displayedDay.locator('.day__number').textContent(), `Day ${day.day}`);
    const date = new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', weekday: 'short', day: 'numeric', month: 'short' });
    assert.equal(await displayedDay.locator('.day__title').textContent(), date.format(new Date(day.date)));
    assert.deepEqual(await displayedDay.locator('.event__name').allTextContents(), day.events.map((event) => `Visit${event.name}`));
    assert.deepEqual(await displayedDay.locator('.event__time').allTextContents(),
      day.events.map((event) => `${clock(event.start_minute)}–${clock(event.end_minute)}`));
    assert.deepEqual(await displayedDay.getByText(/^Travel time /).allTextContents(),
      day.events.map((event) => `Travel time ${duration(event.travel_minutes)}`));
  }
}

function checkRank(offer) {
  const factors = Object.values(offer.score_breakdown).map((value) => Math.round(value * 100));
  assert.equal(Math.round(offer.score * 100), factors.reduce((sum, factor) => sum + factor, 0));
  assert.ok(offer.explanations.length);
}

async function verifyComparison(table, offers, kind, relations = []) {
  const rows = [
    [kind === 'hotel' ? 'Total per room per night' : 'Total per adult', 'total_price', amount],
    ['Base price', 'base_price', amount], ['Taxes', 'taxes', amount], ['Mandatory fees', 'mandatory_fees', amount],
    ['Meal', 'meal'], ['Cancellation', 'cancellation'], ['Payment', 'payment'],
    ['Refundable', 'refundable', (value) => value == null ? missing : value ? 'Yes' : 'No'],
    ['Availability', 'available', (value) => value == null ? missing : value ? 'Available in sample' : 'Unavailable'],
  ];
  const cols = table.getByRole('columnheader');
  assert.equal(await cols.count(), offers.length + 1);
  const source = offers.map((offer) => rawOffer(kind, offer.id));
  for (const [index, offer] of offers.entries()) {
    assert.equal(await cols.nth(index + 1).textContent(), offer.supplier + offer.name);
    assert.equal(offer.supplier, source[index].supplier);
    assert.equal(offer.total_price, fixturePrice(source[index]));
    checkRank(offer);
  }
  for (const [label, field, format = (value) => value || missing] of rows) {
    if (field !== 'total_price') assert.deepEqual(offers.map((offer) => offer[field]), source.map((offer) => offer[field]));
    assert.deepEqual(await readRow(table, label), source.map((offer) => format(field === 'total_price' ? fixturePrice(offer) : offer[field])));
  }
  assert.deepEqual(await readRow(table, 'Preference fit'), offers.map((offer) => fit(offer.score)));
  assert.deepEqual(await readRow(table, 'Fit explanation'), offers.map((offer) => offer.explanations.join(', ')));
  if (kind === 'hotel') {
    assert.deepEqual(await readRow(table, 'Room type'), source.map((offer) => offer.room.name));
    assert.deepEqual(await readRow(table, 'Bed'), source.map((offer) => offer.room.bed));
    assert.deepEqual(await readRow(table, 'Room occupancy'), source.map((offer) => `${offer.room.occupancy} adults`));
  } else {
    const match = {
      equivalent: 'Equivalent experience and inclusions',
      different_inclusions: 'Same core experience, different inclusions',
      related: 'Related experience',
      different: 'Different experience',
    };
    assert.deepEqual(await readRow(table, 'Match'), offers.map((offer) => match[relations.find((relation) => relation.offer_id === offer.id)?.classification] ?? missing));
    assert.deepEqual(await readRow(table, 'Duration'), source.map((offer) => duration(offer.duration_minutes)));
    assert.deepEqual(await readRow(table, 'Access'), source.map((offer) => offer.access));
    assert.deepEqual(await readRow(table, 'Guide included'), source.map((offer) => offer.guide ? 'Yes' : 'No'));
    assert.deepEqual(await readRow(table, 'Transfers included'), source.map((offer) => offer.transfers ? 'Yes' : 'No'));
    assert.deepEqual(await readRow(table, 'Included attractions'), source.map((offer) => offer.included_attractions.join(', ')));
  }
}

async function checkOverflow(page, dialog) {
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Page overflows horizontally');
  if (!dialog) return;
  const bounds = await dialog.boundingBox();
  const { width, height } = page.viewportSize();
  assert.ok(bounds.x >= 0 && bounds.y >= 0 && bounds.x + bounds.width <= width && bounds.y + bounds.height <= height,
    `Drawer exceeds viewport: ${JSON.stringify(bounds)}`);
}

async function Escape(page, opener) {
  await page.keyboard.press('Escape');
  await page.getByRole('dialog').waitFor({ state: 'hidden' });
  assert.notEqual(await page.evaluate(() => document.body.style.overflow), 'hidden');
  if (opener) assert.ok(await opener.evaluate((element) => document.activeElement === element));
}

async function verifyHotelXray(page, data, plan, view) {
  const opener = button(page, 'Compare hotel offers');
  await opener.click();
  const dialog = page.getByRole('dialog', { name: 'Supplier X-Ray' });
  assert.ok(await heading(dialog, 'Supplier X-Ray').evaluate((element) => document.activeElement === element));
  const group = groupFor(data, 'hotel', hotelId);
  const selected = group.offers.find((offer) => offer.id === hotelId);
  const offers = group.offers.filter((offer) => offer.room_group_id === selected.room_group_id);
  const table = dialog.getByRole('table');
  assert.ok(offers.length >= 3);
  assert.equal(offers[0].id, hotelId);
  await verifyComparison(table, offers, 'hotel');
  assert.ok((await readRow(table, 'Change trip')).includes('Unavailable for selection'));
  assert.ok(await dialog.locator('.prism-table-scroll').evaluate((region) => region.scrollWidth > region.clientWidth));
  if (view === 'mobile') {
    const scroll = dialog.locator('.prism-table-scroll');
    const firstHeader = table.getByRole('columnheader', { name: 'Offer details' });
    const x = (await firstHeader.boundingBox()).x;
    await scroll.evaluate((region) => { region.scrollLeft = region.scrollWidth; });
    assert.equal((await firstHeader.boundingBox()).x, x, 'Row-label column should remain sticky');
    await scroll.evaluate((region) => { region.scrollLeft = 0; });
  }
  for (const [id, name] of [['teak-ubud-maple-twin', 'Deluxe Garden Twin'], ['teak-ubud-direct-suite', 'Family Garden Suite']]) {
    await button(dialog, name).click();
    const target = group.offers.find((offer) => offer.id === id);
    const otherRates = group.offers.filter((offer) => offer.room_group_id === target.room_group_id);
    await verifyComparison(dialog.getByRole('table', { name }), otherRates, 'hotel');
  }
  await button(dialog, selected.room.name).click();
  await checkOverflow(page, dialog);
  assert.equal(await page.evaluate(() => document.body.style.overflow), 'hidden');
  await screenshot(page, `${view}-supplier`);
  await button(dialog, 'Close').focus();
  await page.keyboard.press('Shift+Tab');
  assert.ok(await button(dialog, 'Browse all hotels').evaluate((element) => document.activeElement === element));
  await page.keyboard.press('Tab');
  assert.ok(await button(dialog, 'Close').evaluate((element) => document.activeElement === element));
  await Escape(page, opener);
  assert.equal(plan.selection.hotel_offer_id, hotelId);
}

async function openExperience(page, data, id, fromExperience) {
  const opener = fromExperience
    ? button(page.locator('.prism-event').filter({ hasText: fromExperience }), 'Change experience')
    : button(page, 'Browse experiences');
  await opener.click();
  const dialog = page.getByRole('dialog', { name: 'Supplier X-Ray' });
  const group = groupFor(data, 'experience', id);
  if (!fromExperience) await button(dialog, group.name).click();
  const table = dialog.getByRole('table', { name: group.name });
  await table.waitFor();
  return { opener, dialog, group, table };
}

async function verifyPreview(page, response, prefs) {
  const dialog = page.getByRole('dialog', { name: 'Ripple Preview' });
  await dialog.getByText('View detailed impact', { exact: true }).click();
  const table = dialog.getByRole('table', { name: 'Before and after' });
  await table.waitFor();
  for (const [key, label, format, minus, formatDelta = format] of metricFields) {
    const before = response.before.metrics[key];
    const after = response.after.metrics[key];
    const delta = before == null || after == null ? null : key === 'fit_score'
      ? (Math.round(after * 100) - Math.round(before * 100)) / 100
      : after - before;
    assert.equal(response.delta[key], delta, `Server ${key} delta`);
    assert.deepEqual(await readRow(table, label), [format(before), format(after), signed(delta, formatDelta, minus)], `Visible ${key} delta`);
  }
  verifyArithmetic(response.before, prefs);
  if (response.after.feasible) verifyArithmetic(response.after, prefs);
  const explanations = dialog.getByText('Why these metrics changed', { exact: true });
  await explanations.click();
  assert.deepEqual(await explanations.locator('..').locator('li').allTextContents(), [...new Set(response.explanations)]);
  const schedule = dialog.getByText('Schedule comparison · Bali local time', { exact: true });
  await schedule.click();
  assert.deepEqual(await schedule.locator('..').locator('li').allTextContents(),
    [response.before, response.after].flatMap((plan) => plan.schedule.flatMap((day) => day.events.map((event) =>
      `Day ${day.day} · ${clock(event.start_minute)}–${clock(event.end_minute)} · ${event.name} · ${duration(event.travel_minutes)} travel`))));
  await checkOverflow(page, dialog);
  return dialog;
}

function samePlanState(actual, expected) {
  assert.deepEqual(actual.selection, expected.selection);
  assert.deepEqual(actual.metrics, expected.metrics);
  assert.deepEqual(actual.schedule, expected.schedule);
}

async function applyPlan(page, buttonToClick, plan, prefs, calls) {
  const requestCount = calls.length;
  await buttonToClick.click();
  await page.getByRole('dialog').waitFor({ state: 'hidden' });
  assert.equal(calls.length, requestCount, 'Apply uses the completed preview in browser state');
  await verifyPlan(page, plan, prefs);
}

async function verifyAlternatives(dialog, options, lock) {
  const section = dialog.getByRole('heading', { name: 'Feasible alternatives', exact: true }).locator('..');
  const rows = section.locator('.prism-directory > li');
  assert.ok(options.length > 0);
  assert.equal(await rows.count(), options.length);
  for (const [index, option] of options.entries()) {
    assert.equal(option.feasible, true);
    assert.ok(activeIds(option).includes(lock));
    assert.ok(option.selection.locked_offer_ids.includes(lock));
    const row = rows.nth(index);
    assert.ok((await row.textContent()).includes(amount(option.metrics.total)));
    assert.ok((await row.textContent()).includes(option.hotel.name));
    for (const offer of option.experiences) assert.ok((await row.textContent()).includes(offer.name));
  }
  return section.getByRole('button', { name: /^Apply / }).first();
}

async function runDemo(page, view) {
  const calls = [];
  page.on('request', (req) => { if (new URL(req.url()).pathname.startsWith('/api/prism/')) calls.push(req); });
  const initial = await api(page, '/api/prism/demo', 'GET', () => page.goto(`${origin}/?demo=prism`, { waitUntil: 'domcontentloaded' }));
  const baseline = initial.data;
  assert.equal(baseline.demo, true);
  await heading(page, '4 days in Bali').waitFor();
  await verifyPlan(page, baseline.recommended, baseline.preferences);
  await button(page, 'Edit trip').click();
  const form = page.getByRole('form', { name: 'Plan a Bali holiday' });
  await page.waitForFunction(() => {
    const track = document.querySelector('[data-scroll-track]');
    const target = Math.max(0, track.getBoundingClientRect().bottom + window.scrollY - window.innerHeight);
    return Math.abs(window.scrollY - target) <= 1;
  });
  await button(form, 'First day').scrollIntoViewIfNeeded();
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  await button(form, 'First day').click();
  await button(page.getByRole('dialog', { name: 'Choose the first day' }), '14 April 2027').click();
  await form.getByLabel('Trip budget (₹)', { exact: true }).fill('55000');
  await form.getByLabel('Relaxation', { exact: true }).uncheck();
  await form.getByLabel('Adventure', { exact: true }).check();
  await checkOverflow(page);
  if (view === 'desktop') {
    const bounds = await form.boundingBox();
    assert.ok(bounds.y >= 0 && bounds.y + bounds.height <= page.viewportSize().height + 1);
  }
  await screenshot(page, `${view}-form`);
  if (view === 'mobile' && screenshotDir) {
    assert.ok(await form.evaluate((element) => element.scrollHeight > element.clientHeight));
    await form.evaluate((element) => { element.scrollTop = 0; });
    await screenshot(page, 'mobile-form-top');
  }

  const { data, body } = await api(page, '/api/prism/discover', 'POST', () => button(form, 'Find Bali holidays').click());
  const prefs = { ...baseline.preferences, start_date: '2027-04-14', budget: 55000, interests: ['nature', 'culture', 'adventure'] };
  assert.deepEqual(body, prefs);
  assert.deepEqual(data.preferences, prefs);
  assert.ok(data.recommended.feasible);
  await heading(page, '4 days in Bali').waitFor();
  await verifyPlan(page, data.recommended, prefs);
  const expectedScenarios = ['Budget Optimized', 'Balanced', 'Experience First'];
  assert.deepEqual(data.plans.map((plan) => plan.label), expectedScenarios);
  assert.equal(new Set(data.plans.map((plan) => activeIds(plan).join('|'))).size, expectedScenarios.length);
  for (const label of ['Budget Optimized', 'Experience First', 'Balanced']) {
    const select = button(page, `Select ${label}`);
    const candidate = data.plans.find((plan) => plan.label === label);
    assert.ok(candidate.feasible && candidate.metrics.total <= prefs.budget);
    await select.click();
    assert.equal(await select.getAttribute('aria-pressed'), 'true');
    await verifyPlan(page, candidate, prefs);
  }
  const plan = data.plans.find((option) => option.label === 'Balanced');
  await screenshot(page, `${view}-plans`);
  const why = page.getByText('Why this plan fits', { exact: true });
  await why.click();
  assert.deepEqual(await why.locator('..').locator('dd').allTextContents(), Object.values(plan.score_breakdown).map(String));
  assert.deepEqual(await why.locator('..').locator('li').allTextContents(), [...new Set(plan.explanations)]);

  await verifyHotelXray(page, data, plan, view);
  const xray = await openExperience(page, data, conflictId);
  await verifyComparison(xray.table, xray.group.offers, 'experience', xray.group.relations);
  assert.ok((await readRow(xray.table, 'Match')).includes('Same core experience, different inclusions'));
  await checkOverflow(page, xray.dialog);
  await Escape(page, xray.opener);
  console.log(`PASS ${view} discovery, scenario selection and Supplier X-Ray`);

  const lockOffer = rawOffer('experience', lockId);
  const lock = button(page, `Lock experience: ${lockOffer.name}`);
  await lock.click();
  assert.equal(await lock.getAttribute('aria-pressed'), 'true');
  const lockedPlan = { ...plan, selection: { ...plan.selection, locked_offer_ids: [lockId] } };

  async function changeHotel(id) {
    await button(page, 'Browse hotels').click();
    const list = page.getByRole('dialog', { name: 'Supplier X-Ray' });
    const group = groupFor(data, 'hotel', id);
    const offer = group.offers.find((candidate) => candidate.id === id);
    await button(list, group.name).click();
    const matchingRooms = list.getByRole('group', { name: 'Matching room types' });
    if (await matchingRooms.count()) {
      const firstRate = group.offers.find((candidate) => candidate.room_group_id === offer.room_group_id);
      await button(matchingRooms, firstRate.room.name).click();
    }
    return api(page, '/api/prism/ripple', 'POST', () => offerButton(list, 'Preview hotel change', offer, 'hotel').click());
  }

  async function changeExperience(from, to) {
    const compare = await openExperience(page, data, to, rawOffer('experience', from).name);
    await verifyComparison(compare.table, compare.group.offers, 'experience', compare.group.relations);
    const offer = compare.group.offers.find((candidate) => candidate.id === to);
    return api(page, '/api/prism/ripple', 'POST', () => offerButton(compare.dialog, 'Preview replacement', offer, 'experience').click());
  }

  const hotelChange = await changeHotel(cheaperId);
  assert.deepEqual(hotelChange.body, { preferences: prefs, selection: lockedPlan.selection, change_kind: 'hotel', offer_id: cheaperId });
  samePlanState(hotelChange.data.before, lockedPlan);
  assert.equal(hotelChange.data.after.feasible, true);
  assert.equal(hotelChange.data.after.selection.hotel_offer_id, cheaperId);
  assert.deepEqual(hotelChange.data.after.selection.experience_offer_ids, plan.selection.experience_offer_ids);
  assert.ok(hotelChange.data.delta.accommodation < 0 && hotelChange.data.delta.total < 0);
  assert.ok(hotelChange.data.delta.transport > 0 && hotelChange.data.delta.travel_minutes > 0);
  let preview = await verifyPreview(page, hotelChange.data, prefs);
  await verifyAlternatives(preview, hotelChange.data.alternatives, lockId);
  await preview.locator('.attraction-details__body').evaluate((body) => { body.scrollTop = 0; });
  await screenshot(page, `${view}-hotel-ripple`);
  await applyPlan(page, button(preview, 'Apply change'), hotelChange.data.after, prefs, calls);
  assert.equal(await lock.getAttribute('aria-pressed'), 'true');

  const replace = await changeExperience(originalExperienceId, replacementId);
  samePlanState(replace.data.before, hotelChange.data.after);
  assert.deepEqual(replace.body, { preferences: prefs, selection: hotelChange.data.after.selection,
    change_kind: 'experience', offer_id: replacementId, replace_offer_id: originalExperienceId });
  assert.equal(replace.data.after.feasible, true);
  assert.equal(replace.data.after.selection.hotel_offer_id, cheaperId);
  assert.deepEqual(activeIds(replace.data.after).filter((id) => id !== replacementId).sort(),
    activeIds(hotelChange.data.after).filter((id) => id !== originalExperienceId).sort());
  assert.ok(replace.data.delta.activities > 0 && replace.data.delta.transport < 0);
  preview = await verifyPreview(page, replace.data, prefs);
  await preview.locator('.attraction-details__body').evaluate((body) => { body.scrollTop = 0; });
  await screenshot(page, `${view}-experience-ripple`);
  await applyPlan(page, button(preview, 'Apply change'), replace.data.after, prefs, calls);
  assert.equal(await page.evaluate(() => document.activeElement.id), 'holiday');
  assert.equal(await lock.getAttribute('aria-pressed'), 'true');

  const undoExperience = await changeExperience(replacementId, originalExperienceId);
  samePlanState(undoExperience.data.before, replace.data.after);
  samePlanState(undoExperience.data.after, hotelChange.data.after);
  preview = await verifyPreview(page, undoExperience.data, prefs);
  await applyPlan(page, button(preview, 'Apply change'), undoExperience.data.after, prefs, calls);

  const undoHotel = await changeHotel(hotelId);
  samePlanState(undoHotel.data.before, undoExperience.data.after);
  samePlanState(undoHotel.data.after, lockedPlan);
  preview = await verifyPreview(page, undoHotel.data, prefs);
  await applyPlan(page, button(preview, 'Apply change'), undoHotel.data.after, prefs, calls);
  console.log(`PASS ${view} hotel switch, experience replacement and both reversions`);

  const hotelLock = button(page, /^Lock hotel:/);
  await hotelLock.click();
  assert.equal(await hotelLock.getAttribute('aria-pressed'), 'true');
  assert.ok(await button(page, 'Select Budget Optimized').isDisabled());
  await button(page, 'Compare hotel offers').click();
  const lockedDrawer = page.getByRole('dialog', { name: 'Supplier X-Ray' });
  assert.ok((await lockedDrawer.innerText()).includes('Unlock current offer to change'));
  await Escape(page);
  await hotelLock.click();
  assert.equal(await hotelLock.getAttribute('aria-pressed'), 'false');

  const conflict = await openExperience(page, data, conflictId);
  const attempted = conflict.group.offers.find((offer) => offer.id === conflictId);
  const conflictResponse = await api(page, '/api/prism/ripple', 'POST',
    () => offerButton(conflict.dialog, 'Preview addition', attempted, 'experience').click());
  samePlanState(conflictResponse.data.before, lockedPlan);
  assert.equal(conflictResponse.data.after.feasible, false);
  assert.ok(conflictResponse.data.after.violations.some((violation) => violation.includes('20:00')));
  preview = await verifyPreview(page, conflictResponse.data, prefs);
  assert.ok(await button(preview, 'Apply change').isDisabled());
  for (const violation of conflictResponse.data.after.violations) assert.ok((await preview.innerText()).includes(violation));
  const alternative = await verifyAlternatives(preview, conflictResponse.data.alternatives, lockId);
  await applyPlan(page, alternative, conflictResponse.data.alternatives[0], prefs, calls);
  assert.equal(await lock.getAttribute('aria-pressed'), 'true');

  const refreshed = await api(page, '/api/prism/demo', 'GET', () => page.reload({ waitUntil: 'domcontentloaded' }));
  assert.deepEqual(refreshed.data, baseline);
  await heading(page, '4 days in Bali').waitFor();
  await verifyPlan(page, baseline.recommended, baseline.preferences);
  assert.equal(await lock.getAttribute('aria-pressed'), 'false');
  assert.equal(await form.getByLabel('Trip budget (₹)', { exact: true }).inputValue(), String(baseline.preferences.budget));
  for (let i = 0; i < 2; i += 1) {
    const reset = await api(page, '/api/prism/demo', 'GET', () => button(page.locator('#holiday'), 'Reset demo').click());
    assert.deepEqual(reset.data, baseline);
    await heading(page, '4 days in Bali').waitFor();
    await verifyPlan(page, baseline.recommended, baseline.preferences);
  }
  await checkOverflow(page);
  console.log(JSON.stringify({
    viewport: view, preferences: prefs, baseline: baseline.recommended.metrics, searched: plan.metrics,
    hotelDelta: hotelChange.data.delta, experienceDelta: replace.data.delta,
    conflict: conflictResponse.data.after.violations, alternatives: conflictResponse.data.alternatives.length,
    requests: calls.reduce((counts, req) => {
      const key = `${req.method()} ${new URL(req.url()).pathname}`;
      counts[key] = (counts[key] ?? 0) + 1;
      return counts;
    }, {}),
  }));
}

async function verifyUnavailable(page, errors) {
  const demo = '**/api/prism/demo';
  const ripple = '**/api/prism/ripple';
  const fail = (route) => route.abort('failed');
  await page.route(demo, fail);
  await page.goto(`${origin}/?demo=prism`, { waitUntil: 'domcontentloaded' });
  const errorHeading = heading(page, 'Could not load Bali holidays');
  await errorHeading.waitFor();
  assert.match(await page.getByRole('alert').textContent(), /Cannot reach the holiday server/);
  assert.equal(await page.locator('.budget__total').count(), 0);
  await page.unroute(demo, fail);
  const { data } = await api(page, '/api/prism/demo', 'GET', () => button(page, 'Try again').click());
  await heading(page, '4 days in Bali').waitFor();
  await button(page, 'Browse hotels').click();
  const dialog = page.getByRole('dialog', { name: 'Supplier X-Ray' });
  const group = groupFor(data, 'hotel', cheaperId);
  await button(dialog, group.name).click();
  await page.route(ripple, fail);
  const trigger = offerButton(dialog, 'Preview hotel change', group.offers.find((offer) => offer.id === cheaperId), 'hotel');
  await trigger.click();
  const preview = page.getByRole('dialog', { name: 'Ripple Preview' });
  assert.match(await preview.getByRole('alert').textContent(), /Cannot reach the holiday server/);
  assert.equal(await button(preview, 'Apply change').count(), 0);
  await page.unroute(ripple, fail);
  const recovered = await api(page, '/api/prism/ripple', 'POST', () => button(preview, 'Retry preview').click());
  await verifyPreview(page, recovered.data, data.preferences);
  await button(preview, 'Back to supplier offers').click();
  await dialog.waitFor();
  assert.ok(await trigger.evaluate((element) => element === document.activeElement));
  await Escape(page);
  await verifyPlan(page, data.recommended, data.preferences);
  assert.ok(errors.some((log) => log.includes('net::ERR_FAILED')));
  assert.deepEqual(errors.filter((log) => !log.includes('net::ERR_FAILED')), []);
  console.log(`PASS demo and ripple request failure injection and real-API retries (${errors.length} expected Chromium error entries)`);
}

async function verifyOriginal(page, errors) {
  await page.goto(`${origin}/?demo=prism`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('link', { name: 'Original planner', exact: true }).click();
  await page.waitForURL((url) => !url.searchParams.has('demo'));
  await button(page, 'Plan holiday').click();
  await button(page, /Describe your trip/).click();
  await page.locator('#quick-request-text').fill('Plan a 6-night holiday in Japan from Bangalore starting 10 April 2027 for 2 adults and our 6-year-old child, with a budget of 3.5 lakh.');
  await api(page, '/api/parse-trip-request', 'POST', () => button(page, 'Understand My Trip').click());
  await button(page, 'Use Extracted Details').click();
  await api(page, '/api/package-options', 'POST', () => button(page, 'Find Holidays').click());
  await page.locator('.package-options').waitFor();
  await checkOverflow(page);
  assert.deepEqual(errors, []);
}

function browserLog(page) {
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (message) => { if (message.type() === 'error') errors.push(message.text()); });
  page.setDefaultTimeout(60000);
  return errors;
}

async function runAt(label, options, test) {
  const page = await browser.newPage({ ...options, reducedMotion: 'reduce' });
  const errors = browserLog(page);
  try {
    await test(page, errors);
    console.log(`PASS ${label}`);
  } catch (error) {
    console.error(`FAIL ${label}`, page.url(), errors, (await page.locator('body').innerText()).slice(0, 8000));
    await screenshot(page, `${label}-failure`);
    throw error;
  } finally {
    await page.close();
  }
}

try {
  if (screenshotDir) await mkdir(screenshotDir, { recursive: true });
  for (const [view, width, height] of [['desktop', 1366, 768], ['mobile', 390, 844]]) {
    await runAt(view, { viewport: { width, height }, ...(view === 'mobile' && { isMobile: true, hasTouch: true }) },
      async (page, errors) => {
        await runDemo(page, view);
        assert.deepEqual(errors, [], 'Unexpected browser errors');
      });
  }
  await runAt('outage', { viewport: { width: 1366, height: 768 } }, verifyUnavailable);
  if (process.env.PRISM_VERIFY_ORIGINAL !== '0') {
    await runAt('original-planner', { viewport: { width: 1366, height: 768 } }, verifyOriginal);
  }
} finally {
  await browser.close();
}
