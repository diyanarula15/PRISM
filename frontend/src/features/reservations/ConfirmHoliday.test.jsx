import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import PackagePanel from '../PackagePanel.jsx';
import { bookingStore, openPackage, startNewSearch } from '../../state/bookingStore.js';
import { confirmHoliday } from '../../services/reservationsApi.js';
import { getPackage } from '../../services/travelApi.js';

vi.mock('../../services/reservationsApi.js', () => ({ confirmHoliday: vi.fn() }));
vi.mock('../../services/travelApi.js', () => ({
  getPackage: vi.fn(), getHolidaySuppliers: vi.fn(async () => ({ items: [] })), getTourDays: vi.fn(async () => ({ days: {} })),
}));
vi.mock('../../services/savedTripsApi.js', () => ({ listSavedTrips: vi.fn(async () => []) }));

const packageFixture = (id, version = 1) => ({
  id, version, status: 'PLANNED', country: id === 'a' ? 'Japan' : 'France',
  departure: { city: 'Bengaluru', airport: 'BLR' }, city_plan: [],
  nights: 6, start_date: '2027-04-10', end_date: '2027-04-16',
  travelers: { adults: 2, child_ages: [] }, days: [], total_inr: 200000,
  budget: { within_budget: true, budget_inr: 250000, total_inr: 200000 },
  pricing: { total_inr: 200000 },
});
const envelope = (id, version) => ({ status: 'FOUND', package: packageFixture(id, version) });

beforeEach(() => {
  confirmHoliday.mockReset();
  getPackage.mockReset().mockImplementation(async (id) => envelope(id));
  Element.prototype.scrollIntoView ??= vi.fn();
});

afterEach(() => {
  cleanup();
  startNewSearch();
});

async function openReview(user) {
  render(<PackagePanel />);
  await act(async () => openPackage('a'));
  await user.click(await screen.findByRole('button', { name: 'Confirm Holiday' }));
  return within(screen.getByRole('dialog'));
}

describe('confirmation with package navigation', () => {
  it('keeps a different holiday open when a previous holiday’s confirmation returns', async () => {
    let finish;
    confirmHoliday.mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
    const user = userEvent.setup();
    const review = await openReview(user);
    await user.click(review.getByRole('button', { name: 'Confirm Holiday' }));

    await act(async () => openPackage('b'));
    await screen.findByRole('heading', { name: '6 nights in France' });
    await act(async () => finish({ package_id: 'a', reference: '1234567890' }));

    expect(bookingStore.getState().result.packageId).toBe('b');
    expect(new URLSearchParams(window.location.search).get('package')).toBe('b');
  });

  it('reloads a stale holiday and requires a fresh review before it can be confirmed', async () => {
    confirmHoliday.mockRejectedValueOnce(Object.assign(new Error('Reload the latest holiday before confirming.'), {
      body: { error: 'PACKAGE_VERSION_CONFLICT' },
    }));
    const user = userEvent.setup();
    const review = await openReview(user);
    await user.click(review.getByRole('button', { name: 'Confirm Holiday' }));
    await review.findByRole('alert');
    getPackage.mockResolvedValueOnce(envelope('a', 2));

    await user.click(review.getByRole('button', { name: 'Reload latest holiday' }));
    const reviewButton = await screen.findByRole('button', { name: 'Confirm Holiday' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(confirmHoliday).toHaveBeenCalledTimes(1);
    expect(confirmHoliday).toHaveBeenCalledWith('a', 1);

    await user.click(reviewButton);
    expect(bookingStore.getState().result.response.package.version).toBe(2);
    expect(screen.getByRole('dialog')).toBeTruthy();
  });
});
