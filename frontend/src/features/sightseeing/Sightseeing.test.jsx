import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { getExperienceFacets, getPrismDestinations, getSightseeing } from '../../services/prismApi.js';
import Sightseeing from './Sightseeing.jsx';
import { createSightseeingStore } from './sightseeingState.js';

vi.mock('../../services/prismApi.js', () => ({
  getExperienceFacets: vi.fn(), getPrismDestinations: vi.fn(), getSightseeing: vi.fn(),
}));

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
  expect(dialog.getByRole('link').getAttribute('href')).toBe('/?demo=prism&destination=Dubai&experience_group=tower&experience_offer=offer-1&experience_date=2027-04-10');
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
