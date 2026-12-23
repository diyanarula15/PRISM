import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { bookingStore } from '../state/bookingStore.js';
import ChangeDrawer from './ChangeDrawer.jsx';
import { formatINR } from './format.js';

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

/** One TBO fare as the server shapes it: the fields the card, its details and the Choose request read. */
function fare(id, flightNumber, overrides = {}) {
  return {
    id,
    airlines: ['Example Air'],
    flight_number: flightNumber,
    origin: 'BOM',
    destination: 'BKK',
    depart: '2027-04-10T23:30:00+05:30',
    arrive: '2027-04-11T05:30:00+07:00',
    duration_minutes: 240,
    stops: 0,
    via: [],
    legs: [{
      flight_number: flightNumber,
      airline: 'Example Air',
      operated_by: null,
      from: { code: 'BOM', city: 'Mumbai', terminal: null },
      to: { code: 'BKK', city: 'Bangkok', terminal: null },
      depart: '2027-04-10T23:30:00+05:30',
      arrive: '2027-04-11T05:30:00+07:00',
      layover_minutes: null,
    }],
    fare_inr: 18243,
    currency: 'INR',
    checked_bag: '25 kg',
    cabin_bag: '7 kg',
    refundable: false,
    change_fee_inr: null,
    cancel_fee_inr: null,
    seats_left: 9,
    cabin: 'ECONOMY',
    tax_inr: null,
    current: false,
    problem: null,
    price_difference_inr: 1000,
    command: { kind: 'CHANGE_ARRIVAL_FLIGHT', flight_id: id },
    tags: [],
    ...overrides,
  };
}

afterEach(() => {
  cleanup();
  bookingStore.setState(initialBooking);
  vi.unstubAllGlobals();
});

it('shows the ranked flights with their tags, lists the impossible ones with why, and sends the Choose request', async () => {
  const best = fare('TBO-best', 'EX123', { fare_inr: 18243, duration_minutes: 240, tags: ['Best pick', 'Fastest'] });
  const cheap = fare('TBO-cheap', 'EX456', { fare_inr: 15000, duration_minutes: 420, tags: ['Cheapest'] });
  const short = fare('TBO-short', 'EX999', {
    fare_inr: 12000,
    duration_minutes: 200,
    problem: 'Not enough seats for your party.',
    command: null,
    price_difference_inr: null,
  });
  const fetch = vi.fn()
    .mockResolvedValueOnce(jsonResponse({
      source: 'cached',
      checked_at: '2027-04-09T00:00:00Z',
      reason: null,
      message: null,
      rate: null,
      options: [best, cheap, short],
    }))
    .mockReturnValueOnce(new Promise(() => {})); // the preview stays pending; this test only checks the request
  vi.stubGlobal('fetch', fetch);
  openDrawer('arrival_flight');
  render(<ChangeDrawer />);

  const status = screen.getByRole('status');
  await waitFor(() => expect(status.textContent).toContain('3 flights · Prices from'));
  expect(screen.getByText('Best pick')).toBeTruthy();
  expect(screen.getByText('Cheapest')).toBeTruthy();
  expect(screen.getByText('Fastest')).toBeTruthy();
  expect(screen.getByText(formatINR(18243))).toBeTruthy();
  expect(screen.getByText(formatINR(15000))).toBeTruthy();
  expect(screen.getByText('✓ Works with your holiday').closest('li').dataset.pick).toBe('true');
  expect(screen.getAllByText('✓ Works with your holiday')).toHaveLength(1);
  expect(screen.getAllByText('Flight details')).toHaveLength(3);

  // The impossible flight sits in its own section, with the reason, and cannot be chosen.
  expect(screen.getByText('Not possible for this holiday (1)')).toBeTruthy();
  expect(screen.getByText('Not enough seats for your party.')).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Choose: EX999' })).toBeNull();

  const [url, request] = fetch.mock.calls[0];
  expect(url.pathname).toBe('/api/packages/test%2Fpackage/flight-options');
  expect(request.method).toBe('POST');
  expect(request.headers['X-PRISM-Search']).toBe('1');
  expect(JSON.parse(request.body)).toEqual({ direction: 'arrival', base_version: 3 });

  screen.getByRole('button', { name: 'Choose: EX123' }).click();
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
  const [previewUrl, preview] = fetch.mock.calls[1];
  expect(previewUrl.pathname).toBe('/api/packages/test%2Fpackage/preview-change');
  expect(preview.method).toBe('POST');
  expect(JSON.parse(preview.body)).toEqual({ kind: 'CHANGE_ARRIVAL_FLIGHT', flight_id: 'TBO-best', base_version: 3 });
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
  await screen.findByText(/TBO fares are unavailable right now/i);
  expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ direction: 'return', base_version: 4 });
  await act(async () => finishOldSearch(jsonResponse({ source: 'live', options: [] })));
  expect(screen.getByText(/TBO fares are unavailable right now/i)).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Choose Local choice' }).disabled).toBe(false);
});

it('shows why TBO is offline and offers to try again', async () => {
  const message = 'This server was started without the TBO flight login. Start it with ./start.sh.';
  const fetch = vi.fn()
    .mockResolvedValueOnce(jsonResponse({
      source: 'offline', reason: 'not_configured', message, checked_at: null, options: [], rate: null,
    }))
    .mockReturnValueOnce(new Promise(() => {}));
  vi.stubGlobal('fetch', fetch);
  openDrawer('arrival_flight');
  render(<ChangeDrawer />);

  expect(await screen.findByText(message)).toBeTruthy();
  screen.getByRole('button', { name: 'Try TBO again' }).click();
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ direction: 'arrival', base_version: 3 });
});
