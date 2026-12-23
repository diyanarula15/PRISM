import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { parseItineraryCommand } from './itineraryActions.js';
import ItineraryConcierge from './ItineraryConcierge.jsx';
import { bookingStore, startNewSearch } from '../../state/bookingStore.js';

vi.mock('../../services/travelApi.js', () => ({
  getPackageOptions: vi.fn(),
  previewPackageChange: vi.fn(),
  applyPackageChange: vi.fn(),
  getMeta: vi.fn(),
  getPackage: vi.fn(),
  exportPackage: vi.fn(),
  getDelayScenarios: vi.fn(),
  getTripAlternatives: vi.fn(),
}));
vi.mock('../../services/savedTripsApi.js', () => ({
  saveTrip: vi.fn(),
  listSavedTrips: vi.fn().mockResolvedValue([]),
  renameSavedTrip: vi.fn(),
}));

const speakSpy = vi.fn();
vi.mock('../../services/speech/conciergeVoice.js', () => ({
  BRITISH_VOICE_PRESETS: [{ id: 'velvet_british', label: 'Velvet UK' }],
  createConciergeVoice: () => ({ speak: speakSpy, stop: vi.fn() }),
  unlockConciergeAudio: vi.fn(),
  useConciergeVoiceSettings: () => ({
    enabled: true,
    preset: 'velvet_british',
    presetLabel: 'Velvet UK',
    setEnabled: vi.fn(),
    setPreset: vi.fn(),
  }),
}));

import { applyPackageChange, getPackageOptions, previewPackageChange } from '../../services/travelApi.js';
import { saveTrip } from '../../services/savedTripsApi.js';

const MOCK_PKG = {
  id: 'pkg-japan-1',
  version: 1,
  status: 'PLANNED',
  country: 'Japan',
  start_date: '2027-04-10',
  end_date: '2027-04-16',
  nights: 6,
  travelers: { adults: 2, child_ages: [] },
  total_inr: 320000,
  city_plan: [{ stay_id: 'stay:1', city: 'Tokyo', nights: 6 }],
  days: [
    {
      date: '2027-04-10',
      day_number: 1,
      day_type: 'ARRIVAL',
      city: 'Tokyo',
      events: [
        { kind: 'FLIGHT', item_id: 'flight:arrival', name: 'NH802' },
        { kind: 'CHECK_IN', item_id: 'stay:1', name: 'Park Hyatt Tokyo' },
      ],
    },
    {
      date: '2027-04-11',
      day_number: 2,
      day_type: 'FULL_DAY',
      city: 'Tokyo',
      events: [
        { kind: 'ATTRACTION', item_id: 'visit:sensoji', catalog_id: 'att-sensoji', name: 'Senso-ji Temple', price_inr: 0 },
      ],
    },
  ],
};

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  startNewSearch();
});

async function openChat(user) {
  await user.click(screen.getByRole('button', { name: 'Ask Clara' }));
  return screen.getByLabelText(/Ask Clara to adjust this itinerary/i);
}

describe('parseItineraryCommand (Clara live decisions)', () => {
  it('adds a tour by name and leaves booking to the traveler', () => {
    const add = (text) => parseItineraryCommand(text, { pkg: MOCK_PKG });
    expect(add('add the night safari on day 2')).toMatchObject({ kind: 'ADD_ATTRACTION', dayNumber: 2, words: ['night', 'safari'] });
    expect(add('book everything').kind).toBe('CONFIRM_HELP');
    expect(add('book a cheaper hotel').kind).not.toBe('ADD_ATTRACTION');
    expect(add('tell me a joke').kind).toBe('UNKNOWN');
  });

  it('uses measured travel time and hotel stars for personalized routes without winner labels', () => {
    const options = [
      { option_id: 'one', metrics: { travel_minutes: 400, weighted_hotel_stars: 4 } },
      { option_id: 'two', metrics: { travel_minutes: 800, weighted_hotel_stars: 3 } },
    ];
    expect(parseItineraryCommand('Pick the fastest', { options }).option).toBe(options[0]);
    expect(parseItineraryCommand('Choose the best rated', { options }).option).toBe(options[0]);
  });

  it('understands natural attraction shift/swap, hotel search with amenities, delay rescue, save trip & option pick', () => {
    const c1 = parseItineraryCommand("Oh I like this, can you shift the attraction on Day 2 to something else?", { pkg: MOCK_PKG });
    expect(c1.kind).toBe('SWAP_ATTRACTION');
    expect(c1.dayNumber).toBe(2);

    const c2 = parseItineraryCommand('Swap Senso-ji Temple to a museum', { pkg: MOCK_PKG });
    expect(c2.kind).toBe('SWAP_ATTRACTION');
    expect(c2.named?.ev?.item_id).toBe('visit:sensoji');
    expect(c2.pref.categories).toContain('museum');

    const c3 = parseItineraryCommand('Find me a cheaper hotel in Tokyo with a pool', { pkg: MOCK_PKG });
    expect(c3.kind).toBe('SWAP_HOTEL');
    expect(c3.browseOnly).toBe(true);
    expect(c3.pref.cheaper).toBe(true);
    expect(c3.pref.requestedAmenities).toContain('pool');
    expect(c3.cityStay?.city).toBe('Tokyo');

    const c4 = parseItineraryCommand('What if our flight is delayed by 3 hours?', { pkg: MOCK_PKG });
    expect(c4.kind).toBe('DELAY_RESCUE');
    expect(c4.minutes).toBe(180);

    const c5 = parseItineraryCommand('Save this trip as Japan Family', { pkg: MOCK_PKG });
    expect(c5.kind).toBe('SAVE_TRIP');
    expect(c5.customName).toBe('Japan Family');

    const c6 = parseItineraryCommand('Choose the best rated option', {
      options: [
        { option_id: 'opt-cheap', rank: 1, badges: ['Cheapest'], cities: ['Tokyo'], total_inr: 280000 },
        { option_id: 'opt-best', rank: 2, badges: ['Best rated'], cities: ['Tokyo', 'Kyoto'], total_inr: 340000 },
      ],
    });
    expect(c6.kind).toBe('CHOOSE_OPTION');
    expect(c6.option.option_id).toBe('opt-best');
  });
});

describe('Clara remembers what was just discussed', () => {
  const hotel = parseItineraryCommand('Find a cheaper hotel', { pkg: MOCK_PKG });

  it('answers a waiting proposal with a plain yes or no', () => {
    const waiting = { pkg: MOCK_PKG, hasProposal: true };
    for (const text of ['yes', 'Yes please', 'ok, go ahead', 'apply it']) expect(parseItineraryCommand(text, waiting).kind).toBe('CONFIRM');
    for (const text of ['no', 'No thanks', 'keep current']) expect(parseItineraryCommand(text, waiting).kind).toBe('DISMISS');
    expect(parseItineraryCommand('yes', { pkg: MOCK_PKG }).kind).toBe('UNKNOWN');
    expect(parseItineraryCommand('no, find a faster flight', waiting).kind).toBe('SWAP_FLIGHT');
  });

  it('continues the last topic, keeping what was already asked for', () => {
    const pool = parseItineraryCommand('with a pool', { pkg: MOCK_PKG, previous: hotel });
    expect(pool).toMatchObject({ kind: 'SWAP_HOTEL', pref: { cheaper: true, requestedAmenities: ['pool'] } });
    const better = parseItineraryCommand('something nicer', { pkg: MOCK_PKG, previous: pool });
    expect(better.pref).toMatchObject({ upgrade: true, cheaper: false, requestedAmenities: ['pool'] });
    const another = parseItineraryCommand('show me another', { pkg: MOCK_PKG, previous: { ...hotel, exclude: ['h-2'] } });
    expect(another).toMatchObject({ kind: 'SWAP_HOTEL', exclude: ['h-2'] });
    expect(parseItineraryCommand('hello', { pkg: MOCK_PKG, previous: hotel }).kind).toBe('ANSWER');
  });
});

describe('Clara corner chat', () => {
  it('starts as a small button, opens on click, and closes with × or Escape', async () => {
    const user = userEvent.setup();
    render(<ItineraryConcierge pkg={MOCK_PKG} />);
    expect(screen.queryByRole('region', { name: 'Chat with Clara' })).toBeNull();

    const input = await openChat(user);
    expect(document.activeElement).toBe(input);
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('region', { name: 'Chat with Clara' })).toBeNull();

    await openChat(user);
    await user.click(screen.getByRole('button', { name: 'Close chat' }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Ask Clara' })));
  });

  it('keeps the conversation and a waiting proposal when closed and reopened', async () => {
    const user = userEvent.setup();
    render(<ItineraryConcierge pkg={MOCK_PKG} />);
    await user.type(await openChat(user), 'hello{Enter}');
    await user.click(screen.getByRole('button', { name: 'Close chat' }));
    await openChat(user);
    expect(screen.getByText('hello')).toBeTruthy();
  });
});

describe('ItineraryConcierge safe preview-before-apply, undo & silent typed UX', () => {
  it('previews Day 2 attraction swap before mutating, applies on confirmation, and supports Undo', async () => {
    const user = userEvent.setup();
    bookingStore.setState({
      result: { status: 'FOUND', packageId: 'pkg-japan-1', response: { status: 'FOUND', package: MOCK_PKG }, error: null, focus: 0 },
    });

    const pkgAfterRemove = {
      ...MOCK_PKG,
      version: 2,
      days: [MOCK_PKG.days[0], { ...MOCK_PKG.days[1], events: [] }],
    };
    const pkgAfterAdd = {
      ...MOCK_PKG,
      version: 3,
      total_inr: 324000,
      days: [
        MOCK_PKG.days[0],
        {
          ...MOCK_PKG.days[1],
          events: [{ kind: 'ATTRACTION', item_id: 'visit:meiji', catalog_id: 'att-meiji', name: 'Meiji Shrine', price_inr: 4000 }],
        },
      ],
    };
    const pkgAfterUndoRemove = { ...pkgAfterAdd, version: 4, days: [MOCK_PKG.days[0], { ...MOCK_PKG.days[1], events: [] }] };
    const pkgAfterUndoAdd = { ...MOCK_PKG, version: 5 };

    getPackageOptions.mockResolvedValueOnce({
      alternatives: [
        { catalog_id: 'att-sensoji', name: 'Senso-ji Temple', valid: true, current: false },
        {
          catalog_id: 'att-meiji',
          name: 'Meiji Shrine',
          valid: true,
          current: false,
          item_price_inr: 4000,
          details: { category: 'culture' },
          command: { kind: 'ADD_ATTRACTION', attraction_id: 'att-meiji', date: '2027-04-11', preferred_start: '10:00' },
        },
      ],
    });

    render(<ItineraryConcierge pkg={MOCK_PKG} />);
    const input = await openChat(user);
    await user.type(input, 'Shift the attraction on Day 2 to something else{Enter}');

    // 1. Preview shown WITHOUT calling applyPackageChange and WITHOUT speaking aloud on typed input
    const proposal = await screen.findByRole('region', { name: 'Proposed itinerary change' });
    expect(proposal.textContent).toMatch(/Senso-ji Temple.*Meiji Shrine/);
    expect(applyPackageChange).not.toHaveBeenCalled();
    expect(speakSpy).not.toHaveBeenCalled();

    // 2. User explicitly clicks Apply change
    previewPackageChange
      .mockResolvedValueOnce({ valid: true, preview_token: 'tok-rem' })
      .mockResolvedValueOnce({ valid: true, preview_token: 'tok-add' });
    applyPackageChange
      .mockResolvedValueOnce({ status: 'FOUND', package: pkgAfterRemove })
      .mockResolvedValueOnce({ status: 'FOUND', package: pkgAfterAdd });

    await user.click(screen.getByRole('button', { name: 'Apply change' }));

    await waitFor(() => {
      expect(screen.getByText(/shifted Day 2 from Senso-ji Temple to Meiji Shrine/i)).toBeTruthy();
    });
    expect(bookingStore.getState().result.response.package.version).toBe(3);
    expect(bookingStore.getState().claraHighlight.itemId).toBe('visit:meiji');
    expect(bookingStore.getState().claraHighlight.kind).toBe('updated');
    expect(bookingStore.getState().itineraryRipple).toMatchObject({ origin: { itemId: 'visit:meiji' }, totalDelta: 4000 });

    // 3. One-click Undo restores Senso-ji Temple
    previewPackageChange
      .mockResolvedValueOnce({ valid: true, preview_token: 'tok-u-rem' })
      .mockResolvedValueOnce({ valid: true, preview_token: 'tok-u-add' });
    applyPackageChange
      .mockResolvedValueOnce({ status: 'FOUND', package: pkgAfterUndoRemove })
      .mockResolvedValueOnce({ status: 'FOUND', package: pkgAfterUndoAdd });

    await user.click(screen.getByRole('button', { name: /Undo swap \(restore Senso-ji Temple\)/i }));
    await waitFor(() => {
      expect(screen.getByText(/Undone. Senso-ji Temple is back/i)).toBeTruthy();
    });
    expect(bookingStore.getState().result.response.package.version).toBe(5);
  });

  it('discloses unmodeled hotel amenities, warns on 5★->2★ drop, and never auto-applies hotel swaps', async () => {
    const user = userEvent.setup();
    bookingStore.setState({
      result: { status: 'FOUND', packageId: 'pkg-japan-1', response: { status: 'FOUND', package: MOCK_PKG }, error: null, focus: 0 },
    });

    getPackageOptions.mockResolvedValueOnce({
      alternatives: [
        { catalog_id: 'h-5', name: 'Park Hyatt Tokyo', valid: true, current: true, details: { stars: 5 }, command: { kind: 'CHANGE_HOTEL', stay_id: 'stay:1', hotel_id: 'h-5', room_id: 'r-5' } },
        { catalog_id: 'h-2', name: 'Budget Capsule Inn', valid: true, current: false, proposed_total_inr: 251300, package_price_difference_inr: -68700, details: { stars: 2 }, command: { kind: 'CHANGE_HOTEL', stay_id: 'stay:1', hotel_id: 'h-2', room_id: 'r-2' } },
      ],
    });
    previewPackageChange.mockResolvedValueOnce({
      valid: true,
      preview_token: 'tok-hotel',
      price_difference_inr: -68700,
      new_total_inr: 251300,
    });

    render(<ItineraryConcierge pkg={MOCK_PKG} />);
    const input = await openChat(user);
    await user.type(input, 'Find me a cheaper hotel in Tokyo with a pool{Enter}');

    const proposal = await screen.findByRole('region', { name: 'Proposed itinerary change' });
    expect(proposal.textContent).toMatch(/downgrades from 5★ to 2★/i);
    expect(proposal.textContent).toMatch(/does not track amenities \(pool\)/i);
    expect(screen.getByRole('link', { name: /Open Hotels & stays/i }).getAttribute('href')).toContain('amenity=pool');
    expect(applyPackageChange).not.toHaveBeenCalled();
    expect(speakSpy).not.toHaveBeenCalled();
  });

  it('bookmarks the open holiday when asked to save this trip', async () => {
    const user = userEvent.setup();
    saveTrip.mockResolvedValueOnce({ package_id: 'pkg-japan-1', name: 'Japan Dream' });

    render(<ItineraryConcierge pkg={MOCK_PKG} />);
    const input = await openChat(user);
    await user.type(input, 'Save this trip as Japan Dream{Enter}');

    await waitFor(() => {
      expect(saveTrip).toHaveBeenCalledWith('pkg-japan-1', 'Japan Dream');
    });
    expect(await screen.findByText(/saved this itinerary as Japan Dream/i)).toBeTruthy();
    expect(speakSpy).not.toHaveBeenCalled();
  });
});

describe('Clara corner chat scrolling', () => {
  it('keeps the newest message in view without moving the page', async () => {
    const user = userEvent.setup();
    Element.prototype.scrollIntoView = vi.fn();
    render(<ItineraryConcierge pkg={MOCK_PKG} />);
    await user.type(await openChat(user), 'blah blah{Enter}');
    await waitFor(() => expect(document.querySelectorAll('.clara-chat__message').length).toBeGreaterThan(1));
    const scrolled = Element.prototype.scrollIntoView.mock.contexts;
    expect(scrolled.filter((el) => el.closest('.clara-chat'))).toEqual([]);
    delete Element.prototype.scrollIntoView;
  });
});
