// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import TourActions from './TourActions.jsx';
import { activatePackage } from '../../state/journey.js';
import { getTourDays } from '../../services/travelApi.js';

vi.mock('../../services/travelApi.js', () => ({ getTourDays: vi.fn() }));
vi.mock('../../services/prismApi.js', () => ({ bookSightseeing: vi.fn(), getSightseeing: vi.fn() }));
afterEach(cleanup);

let version = 0;
beforeEach(() => {
  version += 1; // the answer is kept per saved version of the holiday
  activatePackage({ id: 'p1', version, status: 'PLANNED', country: 'Singapore', start_date: '2027-04-10', end_date: '2027-04-17',
    travelers: { adults: 2, child_ages: [] }, items: [], city_plan: [{ city: 'Singapore', check_in: '2027-04-10', check_out: '2027-04-17', nights: 7 }] });
});
const tour = { source: 'catalogue', destination: 'Singapore', offer_id: 'walk', group_id: 'g', name: 'Walk', supplier: 'Alpha', date: '2027-04-12' };
const query = () => Object.fromEntries(new URL(screen.getByRole('link', { name: /^Add to Day/ }).href).searchParams);

it('offers only the days the tour fits, with the date on screen first', async () => {
  getTourDays.mockResolvedValue({ days: { walk: ['2027-04-14', '2027-04-12'] } });
  render(<TourActions tour={tour} />);
  await screen.findByRole('link', { name: 'Add to Day 3' });
  expect(query()).toEqual({ package: 'p1', tour: 'walk', destination: 'Singapore', date: '2027-04-12' });
  expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual(['Day 3 · 12 Apr 2027', 'Day 5 · 14 Apr 2027']);
  await userEvent.selectOptions(screen.getByRole('combobox'), '2027-04-14');
  expect(query()).toMatchObject({ date: '2027-04-14', review: '1' }); // another day has another price, so the holiday asks first
});

it('has no add button when no day fits, and keeps it when the check fails', async () => {
  getTourDays.mockResolvedValueOnce({ days: {} });
  const { unmount } = render(<TourActions tour={tour} />);
  await screen.findByText('No free day for this tour in your holiday');
  expect(screen.queryByRole('link', { name: /Add to/ })).toBeNull();
  unmount();

  activatePackage({ id: 'p1', version: 'other', status: 'PLANNED', start_date: '2027-04-10', city_plan: [{ city: 'Singapore' }], items: [] });
  getTourDays.mockRejectedValueOnce(new Error('offline'));
  render(<TourActions tour={tour} />);
  await screen.findByRole('link', { name: 'Add to Day 3' });
});
