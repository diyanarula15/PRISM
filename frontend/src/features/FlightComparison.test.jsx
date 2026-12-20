import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { bookingStore } from '../state/bookingStore.js';
import ChangeDrawer from './ChangeDrawer.jsx';

const initialBooking = bookingStore.getState();

function openDrawer(kind, version = 3) {
  bookingStore.setState({
    result: {
      ...initialBooking.result,
      packageId: 'test/package',
      response: { package: { version } },
    },
    change: {
      ...initialBooking.change,
      status: 'options',
      target: { kind },
      options: {
        kind,
        alternatives: [{ catalog_id: 'local', name: 'Local choice', valid: true, command: {} }],
      },
    },
  });
}

function jsonResponse(data) {
  return { ok: true, json: async () => data };
}

afterEach(() => {
  cleanup();
  bookingStore.setState(initialBooking);
  vi.unstubAllGlobals();
});

it('shows the checked one-way fare, both local dates and the existing package choice', async () => {
  const fetch = vi.fn().mockResolvedValue(jsonResponse({
    source: 'cached',
    checked_at: '2027-04-09T00:00:00Z',
    options: [{
      airline: 'Example Air',
      flight_number: 'EX123',
      origin: 'BOM',
      destination: 'BKK',
      depart: '2027-04-10T23:30:00+05:30',
      arrive: '2027-04-11T05:30:00+07:00',
      fare: '18242.75',
      currency: 'INR',
    }],
  }));
  vi.stubGlobal('fetch', fetch);
  openDrawer('arrival_flight');
  render(<ChangeDrawer />);

  expect(await screen.findByText('INR 18242.75 for your party')).toBeTruthy();
  expect(screen.getByText('Sat 10 Apr 23:30')).toBeTruthy();
  expect(screen.getByText('Sun 11 Apr 05:30')).toBeTruthy();
  expect(screen.getByRole('status').textContent).toContain('TBO staging · Cached search · Checked');
  expect(screen.getByRole('button', { name: 'Choose Local choice' }).disabled).toBe(false);
  const [url, request] = fetch.mock.calls[0];
  expect(url.pathname).toBe('/api/packages/test%2Fpackage/flight-options');
  expect(request.method).toBe('POST');
  expect(request.headers['X-PRISM-Search']).toBe('1');
  expect(JSON.parse(request.body)).toEqual({ direction: 'arrival', base_version: 3 });
});

it('aborts an old flight search and keeps package choices after a comparison failure', async () => {
  let finishOldSearch;
  const fetch = vi.fn()
    .mockImplementationOnce(() => new Promise((resolve) => { finishOldSearch = resolve; }))
    .mockRejectedValueOnce(new Error('Unavailable'));
  vi.stubGlobal('fetch', fetch);
  openDrawer('arrival_flight');
  render(<ChangeDrawer />);
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));

  act(() => openDrawer('return_flight', 4));
  await screen.findByText(/comparison unavailable/i);
  expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ direction: 'return', base_version: 4 });
  await act(async () => finishOldSearch(jsonResponse({ source: 'live', options: [] })));
  expect(screen.getByText(/comparison unavailable/i)).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Choose Local choice' }).disabled).toBe(false);
});
