import { StrictMode } from 'react';
import { parseSightseeingRequest } from '../../services/quickRequestApi.js';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { getExperienceFacets, getPrismDestinations, getSightseeing, getSightseeingCalendar, getSightseeingListing } from '../../services/prismApi.js';
import Sightseeing from './Sightseeing.jsx';
import { createSightseeingStore } from './sightseeingState.js';

vi.mock('../../services/prismApi.js', () => ({
  getExperienceFacets: vi.fn(), getPrismDestinations: vi.fn(), getSightseeing: vi.fn(), getSightseeingCalendar: vi.fn(), getSightseeingListing: vi.fn(),
}));

vi.mock('../../services/quickRequestApi.js', () => ({ parseSightseeingRequest: vi.fn() }));

const offer = {
  id: 'offer-1', name: 'Observation deck with pickup', supplier: 'Local tours',
  fee_basis: 'per_person', price_inr: 4500, cancellation: 'Free cancellation until 24 hours before',
  languages: ['spanish'], available_spots: 5,
};
const group = {
  name: 'Burj Khalifa', id: 'tower', category: 'cultural_tour', offer_count: 1, supplier_count: 1, variant_count: 1,
  variants: [{ access: 'Priority pass', duration_minutes: 90, guided: true, transfer: true, meal: null, offers: [offer] }],
};
const data = { total: 1, matching_offers: 1, items: [group], date_range: { start: '2027-04-01', end: '2027-04-30' } };

beforeEach(() => {
  vi.resetAllMocks();
  getPrismDestinations.mockResolvedValue({ destinations: ['Bali', 'Dubai'].map(name => ({ name, counts: { canonical_experiences: 1 } })) });
  getExperienceFacets.mockResolvedValue({
    categories: ['adventure'], languages: [{ language: 'spanish', attractions: 1 }], listings: 10, attractions: 4, transfer: 1,
    freshness: { scanned: 20, unchanged: 19, extracted: 1, removed: 0 },
  });
  getSightseeing.mockResolvedValue(data);
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
});

afterEach(cleanup);

it('uses the same listings for both views and passes the selected dated offer to the planner', async () => {
  render(<Sightseeing />);
  await screen.findByText('Burj Khalifa');
  expect(screen.getByLabelText('Destination').value).toBe('Dubai');
  fireEvent.click(screen.getByLabelText('Select visit date'));
  fireEvent.click(within(screen.getByRole('dialog')).getByText('10'));
  await screen.findByText('Stored availability for 10 Apr 2027');
  fireEvent.click(screen.getByRole('button', { name: 'Supplier listings' }));
  fireEvent.click(screen.getByText('See group →'));
  const dialog = within(screen.getByRole('dialog'));
  expect(dialog.getByText('Guide · Spanish')).toBeTruthy();
  expect(dialog.getByText(/Meal unlisted/)).toBeTruthy();
  expect(dialog.getByText('5 spots left')).toBeTruthy();
  expect(dialog.getByRole('link').getAttribute('href')).toBe('/?demo=prism&destination=Dubai&experience_group=tower&experience_offer=offer-1&resume=1&experience_date=2027-04-10');
  expect(getSightseeing).toHaveBeenCalledTimes(2);
});

it('sends combined listing constraints, clears an empty result and resets on city changes', async () => {
  render(<Sightseeing />);
  await screen.findByText('Burj Khalifa');
  fireEvent.change(screen.getByLabelText('Tour category'), { target: { value: 'adventure' } });
  await screen.findByText('Burj Khalifa');
  fireEvent.change(screen.getByLabelText('Guide language'), { target: { value: 'spanish' } });
  await screen.findByText('Burj Khalifa');
  getSightseeing.mockResolvedValueOnce({ ...data, items: [], total: 0, matching_offers: 0 });
  fireEvent.click(screen.getByRole('button', { name: 'Transfers included' }));
  await screen.findByText(/No listing matches/);
  expect(getSightseeing.mock.lastCall[0]).toMatchObject({ category: 'adventure', language: 'spanish', transfer: true });
  fireEvent.click(screen.getByText('Show all attractions'));
  await screen.findByText('Burj Khalifa');
  fireEvent.change(screen.getByLabelText('Destination'), { target: { value: 'Bali' } });
  await waitFor(() => expect(getSightseeing.mock.lastCall[0]).toEqual({ destination: 'Bali', limit: 12, offset: 0 }));
});

it('exposes refresh evidence and recovers from an unavailable API', async () => {
  getPrismDestinations.mockRejectedValueOnce(new Error('Connection failed'));
  render(<Sightseeing />);
  await screen.findByRole('alert');
  fireEvent.click(screen.getByText('Retry'));
  fireEvent.click(await screen.findByText(/How PRISM groups tours/));
  expect(screen.getByText(/19 unchanged · 1 extracted/)).toBeTruthy();
  fireEvent.click(screen.getByText('Recheck stored records'));
  await screen.findByText('Check complete');
  expect(getExperienceFacets).toHaveBeenCalledTimes(2);
});

it('ignores late responses when switching cities', async () => {
  const store = createSightseeingStore();
  let resolve;
  getSightseeing.mockReturnValueOnce(new Promise(done => { resolve = done; }));
  const first = store.start();
  await waitFor(() => expect(getSightseeing).toHaveBeenCalledTimes(1));
  const signal = getSightseeing.mock.lastCall[1].signal;
  await store.selectDestination('Bali');
  resolve({ ...data, total: 99 });
  await first;
  expect(signal.aborted).toBe(true);
  expect(store.getState().result.total).toBe(1);
  store.cancel();
});

const week = {
  days: [
    { date: '2027-04-06', status: 'available', attractions: 1, listings: 1, min_price_inr: 4500, fee_basis: 'per_person' },
    { date: '2027-04-07', status: 'unavailable', attractions: 0, listings: 0 },
    { date: '2027-04-08', status: 'available', attractions: 1, listings: 2, min_price_inr: null, fee_basis: null },
    { date: '2027-04-09', status: 'unknown', attractions: 0, listings: 0 },
  ],
};

async function openBlockedDate() {
  getSightseeingCalendar.mockResolvedValue(week);
  render(<Sightseeing />);
  await screen.findByText('Burj Khalifa');
  fireEvent.change(screen.getByLabelText('Guide language'), { target: { value: 'spanish' } });
  await screen.findByText('Burj Khalifa');
  getSightseeing.mockResolvedValueOnce({ ...data, items: [], total: 0, matching_offers: 0 });
  fireEvent.click(screen.getByLabelText('Select visit date'));
  fireEvent.click(within(screen.getByRole('dialog')).getByText('7'));
  await screen.findByText('Sold out or closed');
}

it('finds nearby dates without relaxing filters and rechecks the exact day on selection', async () => {
  await openBlockedDate();
  expect(getSightseeingCalendar.mock.lastCall[0]).toEqual({
    destination: 'Dubai', language: 'spanish', start: '2027-04-04', days: 7,
  });
  const dates = within(screen.getByRole('region', { name: 'Compare visit dates' }));
  expect(dates.getByText('Unverified').closest('button').disabled).toBe(true);
  expect(dates.getByText('Sold out or closed').closest('button').disabled).toBe(true);
  expect(dates.getAllByText(/From ₹/)).toHaveLength(1);
  fireEvent.click(dates.getByText(/Try Thu 8 Apr/));
  await screen.findByText('Burj Khalifa');
  expect(getSightseeing.mock.lastCall[0]).toMatchObject({ date: '2027-04-08', language: 'spanish' });
  expect(getSightseeingCalendar).toHaveBeenCalledTimes(1);
});

it('changes only the language requirement when explicitly asked for another guided option', async () => {
  await openBlockedDate();
  fireEvent.click(screen.getByText(/check other guide languages/));
  await screen.findByText('Burj Khalifa');
  expect(getSightseeing.mock.lastCall[0]).toMatchObject({ date: '2027-04-07', guided: true });
  expect(getSightseeing.mock.lastCall[0].language).toBeUndefined();
  expect(screen.getByLabelText('Guide language').value).toBe('');
});

it('loads dates on demand, limits the last week and discards obsolete calendar responses', async () => {
  const store = createSightseeingStore();
  await store.start();
  expect(getSightseeingCalendar).not.toHaveBeenCalled();
  let resolve;
  getSightseeingCalendar.mockReturnValueOnce(new Promise(done => { resolve = done; }));
  const pending = store.compareDates('2027-04-29');
  expect(getSightseeingCalendar.mock.lastCall[0].days).toBe(2);
  const signal = getSightseeingCalendar.mock.lastCall[1].signal;
  await store.selectDestination('Bali');
  resolve(week);
  await pending;
  expect(signal.aborted).toBe(true);
  expect(store.getState().calendar.open).toBe(false);
  store.cancel();
});

it('keeps the displayed week on filter changes and retries a failed calendar independently', async () => {
  getSightseeingCalendar.mockRejectedValueOnce(new Error('Calendar unavailable')).mockResolvedValue(week);
  render(<Sightseeing />);
  await screen.findByText('Burj Khalifa');
  fireEvent.click(screen.getByText('Compare dates'));
  await screen.findByText(/Calendar unavailable/);
  expect(screen.getByText('Burj Khalifa')).toBeTruthy();
  fireEvent.click(screen.getByText('Retry dates'));
  await screen.findByText('Unverified');
  fireEvent.click(screen.getByLabelText('Later dates'));
  await screen.findByText('Unverified');
  fireEvent.change(screen.getByLabelText('Guide language'), { target: { value: 'spanish' } });
  await screen.findByText('Unverified');
  expect(getSightseeingCalendar.mock.lastCall[0]).toMatchObject({ start: '2027-04-08', language: 'spanish' });
  fireEvent.click(screen.getByText('Hide dates'));
  expect(screen.queryByText('Unverified')).toBeNull();
});

it('opens the heritage collection, filters by country and distinguishes site facts from demo offers', async () => {
  window.history.replaceState({}, '', '/?view=heritage');
  try {
    getPrismDestinations.mockResolvedValue({ destinations: [
      { name: 'Dubai', counts: { canonical_experiences: 30 } },
      { name: 'World Heritage', counts: { canonical_experiences: 1247 } },
    ] });
    getExperienceFacets.mockResolvedValue({
      languages: [], countries: ['India', 'Peru'], listings: 3741, attractions: 1247,
    });
    getSightseeing.mockResolvedValue({ ...data, items: [{ ...group, name: 'Taj Mahal',
      site: { id: '252', countries: ['India'], year: 1983, lat: 27.17, lng: 78.04 } }] });
    render(<Sightseeing />);
    await screen.findByText('Taj Mahal');
    expect(screen.getByLabelText('Destination').value).toBe('World Heritage');
    fireEvent.change(screen.getByLabelText('Country or territory'), { target: { value: 'India' } });
    fireEvent.click(await screen.findByText('Taj Mahal'));
    expect(getSightseeing.mock.lastCall[0]).toMatchObject({ country: 'India', destination: 'World Heritage' });
    expect(screen.getByText(/UNESCO site record/).href).toBe('https://whc.unesco.org/en/list/252/');
    expect(screen.queryByText(/Pair with a hotel stay/)).toBeNull();
    expect(screen.getByText(/exclude admission/)).toBeTruthy();
  } finally {
    window.history.replaceState({}, '', '/');
  }
});

function snapshotMocks() {
  const dates = ['2026-10-30', '2026-11-06', '2026-11-30', '2027-01-30'];
  const suppliers = ['SupplierA', 'SupplierB'];
  getPrismDestinations.mockResolvedValue({ destinations: [], sightseeing_destinations: ['Dubai', 'Paris', 'Orlando']
    .map(name => ({ name, counts: { canonical_experiences: 1 } })) });
  getExperienceFacets.mockResolvedValue({ languages: [], categories: [], listings: 2, attractions: 1, suppliers,
    recordings: 6, snapshot_dates: dates, meal: 1, refundable: 1 });
  const listings = suppliers.map((supplier, i) => ({ ...offer, supplier, id: supplier, name: 'Museum entry',
    observed: dates[0], source_price: i ? '10.111' : '10.99', currency: i ? 'EUR' : 'USD' }));
  getSightseeing.mockResolvedValue({ ...data, snapshots: dates.map(date => ({ date, listings: 2 })),
    items: [{ ...group, variants: undefined, listings, offer_count: 2,
      comparison: { date: dates[0], offers: listings, same_duration: true } }] });
  getSightseeingListing.mockResolvedValue({ images: [], prices: [], summary: 'A local guide' });
  return dates;
}

it('compares dated supplier listings and opens an individual row without offering live booking', async () => {
  snapshotMocks();
  render(<Sightseeing />);
  fireEvent.click(await screen.findByText('6 Nov 2026'));
  await screen.findByText('Burj Khalifa');
  fireEvent.change(screen.getByLabelText('Supplier'), { target: { value: 'SupplierA' } });
  fireEvent.click(await screen.findByText('Burj Khalifa'));
  expect(getSightseeing.mock.lastCall[0]).toMatchObject({ supplier: 'SupplierA', date: '2026-11-06' });
  expect(getSightseeingCalendar).not.toHaveBeenCalled();
  const dialog = within(screen.getByRole('dialog'));
  expect((await dialog.findAllByText('A local guide'))).toHaveLength(2);
  expect(dialog.getByText(/Matching titles and durations/)).toBeTruthy();
  expect(dialog.getAllByText('Not listed')).toHaveLength(8);
  expect(dialog.queryByRole('link')).toBeNull();
  fireEvent.click(dialog.getByRole('button', { name: /Close/i }));
  fireEvent.click(screen.getByRole('button', { name: 'Supplier listings' }));
  fireEvent.click(screen.getByText('EUR 10.111'));
  expect(screen.getByLabelText('Tour from Supplier B').value).toBe('SupplierB');
  expect(screen.getByText('Compare matching titles')).toBeTruthy();
});

it('runs a Clara handoff once, uses the new city facets and lets a manual city change stick', async () => {
  window.history.replaceState({}, '', '/?view=sightseeing&ask=Louvre%20in%20Paris');
  try {
    const dates = snapshotMocks();
    parseSightseeingRequest.mockResolvedValue({ status: 'UPDATED', destination: 'Paris',
      filters: { q: 'louvre' }, applied: ['destination', 'q'], concierge_reply: 'Showing Louvre in Paris.' });
    render(<StrictMode><Sightseeing /></StrictMode>);
    await waitFor(() => expect(getSightseeing.mock.lastCall?.[0]).toMatchObject({ destination: 'Paris', q: 'louvre' }));
    expect(parseSightseeingRequest).toHaveBeenCalledWith('Louvre in Paris', expect.objectContaining({ snapshot_dates: dates }));
    expect(parseSightseeingRequest).toHaveBeenCalledTimes(2);
    expect(getExperienceFacets.mock.calls.filter(([name]) => name === 'Paris')).toHaveLength(1);
    fireEvent.change(screen.getByLabelText('Destination'), { target: { value: 'Orlando' } });
    await screen.findByText('Burj Khalifa');
    expect(screen.getByLabelText('Destination').value).toBe('Orlando');
    expect(screen.queryByText('Showing Louvre in Paris.')).toBeNull();
    expect(parseSightseeingRequest).toHaveBeenCalledTimes(2);
  } finally {
    window.history.replaceState({}, '', '/');
  }
});

it('keeps Clara available in browsers without speech recognition and focuses the typed fallback', async () => {
  render(<Sightseeing />);
  const mic = screen.getByRole('button', { name: 'Ask Clara by voice' });
  expect(mic.disabled).toBe(false);
  fireEvent.click(mic);
  expect((await screen.findByRole('alert')).textContent).toMatch(/voice input is unavailable|microphone access requires/i);
  const input = screen.getByLabelText('Tell Clara what you want to see');
  await waitFor(() => expect(document.activeElement).toBe(input));
  fireEvent.change(input, { target: { value: 'Burj Khalifa' } });
  expect(screen.queryByRole('alert')).toBeNull();
});

it('allows a request while the first page loads and waits for its date context', async () => {
  let resolve;
  getSightseeing.mockReturnValueOnce(new Promise(done => { resolve = done; }));
  parseSightseeingRequest.mockResolvedValue({ status: 'UPDATED', filters: { q: 'tower' }, applied: ['q'] });
  render(<Sightseeing />);
  const input = screen.getByLabelText('Tell Clara what you want to see');
  fireEvent.change(input, { target: { value: 'Tower' } });
  fireEvent.keyDown(input, { key: 'Enter' });
  expect(parseSightseeingRequest).not.toHaveBeenCalled();
  resolve(data);
  await waitFor(() => expect(parseSightseeingRequest).toHaveBeenCalledWith('Tower', expect.objectContaining({
    destination: 'Dubai', date_range: data.date_range,
  })));
});

it('renders attraction photos on sample-catalogue cards and in the details dialog while keeping Postcard fallback', async () => {
  const withPhoto = {
    ...group,
    image: '/api/prism/sightseeing/photos/dubai-burj-khalifa-at-the-top-observatory?w=640',
    image_credit: 'Photo: Test Author, CC BY-SA 4.0 (Wikimedia Commons)',
  };
  getSightseeing.mockResolvedValueOnce({ ...data, items: [withPhoto] });
  const { container } = render(<Sightseeing />);
  await screen.findByText('Burj Khalifa');
  const cardImg = container.querySelector('.sg-card img.sg-photo');
  expect(cardImg).toBeTruthy();
  expect(cardImg.getAttribute('src')).toBe(withPhoto.image);
  fireEvent.click(screen.getByText('Burj Khalifa'));
  const dialog = within(screen.getByRole('dialog'));
  const modalImg = screen.getByRole('dialog').querySelector('.sg-gallery img.sg-photo');
  expect(modalImg).toBeTruthy();
  expect(modalImg.getAttribute('src')).toBe(withPhoto.image);
  expect(dialog.getByText(withPhoto.image_credit)).toBeTruthy();
  expect(dialog.getByRole('link').getAttribute('href')).toContain('experience_group=tower');
});
