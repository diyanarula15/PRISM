// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import HotelPicker from './HotelPicker.jsx';
import { selectChangeOption } from '../state/bookingStore.js';

vi.mock('../state/bookingStore.js', () => ({ selectChangeOption: vi.fn() }));
beforeEach(() => vi.clearAllMocks());
afterEach(cleanup);

const rate = (offer_id, supplier, meal, price_inr, free_cancellation, best = null) => ({ offer_id, supplier, name: 'Deluxe King', meal, price_inr,
  free_cancellation, cancellation: free_cancellation ? 'Free until 24h' : 'No refund', best, unavailable_reason: null });
const hotel = (id, name, stars, offers, extra) => ({ catalog_id: id, room_id: offers?.[0].offer_id, name, valid: true, current: false, reasons: [],
  item_price_inr: offers?.[0].price_inr, details: { stars, rating: 7, supplier_offers: offers }, command: {}, ...extra });
const options = { kind: 'hotel', target_item_id: 'stay-1', alternatives: [
  hotel('grand', 'Grand', 5, [rate('g1', 'Alpha', 'Room only', 9000, false, { suppliers: 3, saving_inr: 500 }), rate('g2', 'Beta', 'Half board', 14000, true)]),
  hotel('plain', 'Plain', 3, [rate('p1', 'Alpha', 'Room only', 4000, true)]),
  hotel('cafe', 'Cafe', 3, [rate('c1', 'Beta', 'Breakfast', 6000, true)]),
  hotel('full', 'Full House', 4, null, { valid: false, reasons: ['Sold out on 12 Apr.'], room_id: 'f1', room_name: 'Twin' }),
] };
const names = () => [...document.querySelectorAll('.hotel-picker > .fares > li')].map((row) => row.dataset.hotel);

it('moves hotels that match every filter to the top, with the matching rate and its price', async () => {
  const user = userEvent.setup();
  render(<HotelPicker options={options} busy={false} selectedKey={null} />);
  expect(names()).toEqual(['grand', 'plain', 'cafe']); // the backend's order until a filter is on
  await user.click(screen.getByRole('button', { name: /Breakfast included/ }));
  await user.click(screen.getByRole('button', { name: /Free cancellation/ }));
  expect(screen.getByText(/^2 matches/)).toBeTruthy();
  expect(names()).toEqual(['cafe', 'grand']); // half board includes breakfast
  expect(screen.getByText('Other hotels (1)')).toBeTruthy();
  await user.click(screen.getByRole('button', { name: 'Choose: Grand, Deluxe King, Beta' }));
  expect(selectChangeOption).toHaveBeenCalledWith({ catalog_id: 'grand', room_id: 'g2',
    command: { kind: 'CHANGE_HOTEL', stay_id: 'stay-1', hotel_id: 'grand', room_id: 'g2' } });
});

it('keeps a hotel that cannot work at the bottom with its reason and no button', () => {
  render(<HotelPicker options={options} busy={false} selectedKey={null} />);
  const none = screen.getByText('Not possible for this holiday (1)').closest('details');
  expect(within(none).getByText('Sold out on 12 Apr.')).toBeTruthy();
  expect(within(none).queryByRole('button')).toBeNull();
});
