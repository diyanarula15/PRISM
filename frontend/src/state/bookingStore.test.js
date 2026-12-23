// Store flows: "Search a new trip" starts blank; "Back to all options" returns to the list a package came from.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../services/apiClient.js';
import { searchPackageOptions, selectPackageOption } from '../services/packageOptionsApi.js';
import { applyPackageChange, getDelayScenarios, getPackage, getPackageOptions, getTripAlternatives, previewPackageChange } from '../services/travelApi.js';

const api = vi.hoisted(() => ({
  options: {
    status: 'OPTIONS',
    search_id: 'search-1',
    options: [{ option_id: 'opt-1' }, { option_id: 'opt-2' }, { option_id: 'opt-3' }],
  },
}));

vi.mock('../services/packageOptionsApi.js', () => ({
  searchPackageOptions: vi.fn(async () => api.options),
  selectPackageOption: vi.fn(async (_searchId, optionId) => ({
    status: 'FOUND',
    package: { id: `pkg-${optionId}`, status: 'PLANNED' },
  })),
}));

vi.mock('../services/travelApi.js', () => ({
  applyPackageChange: vi.fn(),
  getDelayScenarios: vi.fn(),
  getPackage: vi.fn(async (id) => ({ status: 'FOUND', package: { id, status: 'PLANNED', version: 1 } })),
  getPackageOptions: vi.fn(),
  getTripAlternatives: vi.fn(),
  previewPackageChange: vi.fn(),
}));

const store = await import('./bookingStore.js');
const { EMPTY_FORM, backToOptions, bookingStore, canGoBackToOptions, choosePackageOption, generatePackage, setField, startNewSearch } = store;

function fillForm() {
  setField('departure', 'BLR');
  setField('country', 'Japan');
  setField('start_date', '2027-04-10');
  setField('nights', '6');
  setField('adults', '2');
  setField('child_ages', '6, 9');
  setField('budget', '350000');
}

afterEach(() => {
  startNewSearch();
  vi.clearAllMocks();
});

function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

describe('startNewSearch', () => {
  it('clears every field the previous trip filled in', () => {
    fillForm();
    startNewSearch();
    const state = bookingStore.getState();
    expect(state.form).toEqual(EMPTY_FORM);
    expect(state.submit.status).toBe('idle');
  });
});

describe('back to all options', () => {
  it('reopens the same options list after choosing one, and choosing another works', async () => {
    fillForm();
    await generatePackage();
    expect(bookingStore.getState().result.status).toBe('OPTIONS');

    await choosePackageOption('opt-2');
    let state = bookingStore.getState();
    expect(state.result.packageId).toBe('pkg-opt-2');
    expect(canGoBackToOptions(state)).toBe(true);

    backToOptions();
    state = bookingStore.getState();
    expect(state.result.status).toBe('OPTIONS');
    expect(state.result.response.search_id).toBe('search-1');
    expect(state.result.response.options).toHaveLength(3);

    await choosePackageOption('opt-3');
    state = bookingStore.getState();
    expect(state.result.packageId).toBe('pkg-opt-3');
    expect(state.optionsBack.chosen).toEqual(['pkg-opt-2', 'pkg-opt-3']);
    expect(canGoBackToOptions(state)).toBe(true);
  });

  it('is not offered after a new search', async () => {
    fillForm();
    await generatePackage();
    await choosePackageOption('opt-1');
    startNewSearch();
    expect(canGoBackToOptions(bookingStore.getState())).toBe(false);
    expect(bookingStore.getState().optionsBack).toBeNull();
  });

  it('retains the current package’s options after a failed new search', async () => {
    await generatePackage();
    await choosePackageOption('opt-1');
    searchPackageOptions.mockRejectedValueOnce(new Error('Unavailable'));
    await generatePackage();
    expect(canGoBackToOptions(bookingStore.getState())).toBe(true);
    backToOptions();
    expect(bookingStore.getState().result.response).toBe(api.options);
  });

  it('ignores a late option selection error after leaving and returning to its list', async () => {
    await generatePackage();
    await choosePackageOption('opt-1');
    backToOptions();
    const old = deferred();
    selectPackageOption.mockReturnValueOnce(old.promise);
    const selection = choosePackageOption('opt-2');
    await store.loadPackage('pkg-opt-1');
    backToOptions();
    const next = deferred();
    selectPackageOption.mockReturnValueOnce(next.promise);
    const latestSelection = choosePackageOption('opt-3');

    old.reject(new Error('Connection lost'));
    await selection;
    expect(bookingStore.getState().optionPick).toMatchObject({ selectingId: 'opt-3', error: null });
    next.resolve({ status: 'FOUND', package: { id: 'pkg-opt-3' } });
    await latestSelection;
  });
});

describe('package navigation and pending requests', () => {
  it('prefills the newly opened holiday until the traveler edits the planner', async () => {
    for (const [id, country] of [['a', 'Japan'], ['b', 'France'], ['c', 'Italy']]) {
      getPackage.mockResolvedValueOnce({ status: 'FOUND', package: { id, request: { country } } });
    }
    await store.loadPackage('a');
    expect(bookingStore.getState().form.country).toBe('Japan');
    await store.loadPackage('b');
    expect(bookingStore.getState().form.country).toBe('France');
    setField('country', 'Indonesia');
    await store.loadPackage('c');
    expect(bookingStore.getState().form.country).toBe('Indonesia');
  });

  it('opens a legacy package in the original planner from PRISM mode', async () => {
    try {
      window.history.replaceState(null, '', '/?demo=prism&campaign=travel');
      store.openPackage('saved-1');
      await Promise.resolve();
      expect(window.location.search).toBe('?campaign=travel&package=saved-1');
    } finally {
      window.history.replaceState(null, '', '/');
    }
  });

  it('releases the form when opening a saved holiday supersedes a pending search', async () => {
    const response = deferred();
    searchPackageOptions.mockReturnValueOnce(response.promise);
    const search = generatePackage();
    store.openPackage('saved-1');
    await Promise.resolve();
    response.resolve(api.options);
    await search;

    expect(bookingStore.getState().result.packageId).toBe('saved-1');
    expect(bookingStore.getState().submit.status).toBe('idle');
    await generatePackage();
    expect(bookingStore.getState().result.status).toBe('OPTIONS');
  });

  it('ignores validation errors from a superseded search', async () => {
    const response = deferred();
    searchPackageOptions.mockReturnValueOnce(response.promise);
    const search = generatePackage();
    store.openPackage('saved-2');
    await Promise.resolve();
    response.reject(new ApiError(422, 'Invalid trip', { message: 'Invalid trip', field_errors: { country: ['Choose a country'] } }));
    await search;

    expect(bookingStore.getState().result.packageId).toBe('saved-2');
    expect(bookingStore.getState().submit).toEqual({ status: 'idle', fieldErrors: {}, message: null });
  });

  it('honors browser Back to the planner even while replacement options are loading', async () => {
    const stop = store.startUrlSync();
    try {
      store.openPackage('saved-3');
      await Promise.resolve();
      const response = deferred();
      searchPackageOptions.mockReturnValueOnce(response.promise);
      const search = generatePackage();
      window.history.replaceState(null, '', '/');
      window.dispatchEvent(new PopStateEvent('popstate'));
      response.resolve(api.options);
      await search;

      expect(bookingStore.getState().result.status).toBe('EMPTY');
      expect(bookingStore.getState().submit.status).toBe('idle');
    } finally {
      stop();
    }
  });

  it('does not reopen a change drawer, delay panel or hotel drawer on a different holiday', async () => {
    await store.loadPackage('a');
    const choices = deferred();
    const delay = deferred();
    getPackageOptions.mockReturnValueOnce(choices.promise);
    getDelayScenarios.mockReturnValueOnce(delay.promise);
    const change = store.openChange({ kind: 'hotel', stay_id: 'stay:a' });
    store.openDelayRescue();
    store.openHotelDetails({ hotel_id: 'hotel-a', stay_id: 'stay:a' });

    await store.loadPackage('b');
    choices.resolve({ options: [] });
    delay.resolve({ package_id: 'a', base_version: 1, scenarios: [] });
    await change;

    expect(bookingStore.getState().change.status).toBe('closed');
    expect(bookingStore.getState().delay).toMatchObject({ status: 'idle', batch: null });
    expect(bookingStore.getState().hotelDetails.open).toBe(false);
  });

  it('does not write an older package or URL when a submitted change finishes after navigation', async () => {
    await store.loadPackage('a');
    previewPackageChange.mockResolvedValueOnce({ valid: true, preview_token: 'token' });
    await store.previewRemoveAttraction('visit:a');
    const response = deferred();
    applyPackageChange.mockReturnValueOnce(response.promise);
    const apply = store.applyChange();
    store.openPackage('b');
    await Promise.resolve();
    response.resolve({ status: 'FOUND', package: { id: 'a', version: 2 } });
    await apply;

    expect(store.packageIdFromUrl()).toBe('b');
    expect(bookingStore.getState().result.response.package.id).toBe('b');
  });

  it('ignores a late version-conflict refresh after navigation', async () => {
    await store.loadPackage('a');
    const response = deferred();
    getDelayScenarios.mockRejectedValueOnce(new ApiError(409, 'Package changed', { error: 'PACKAGE_VERSION_CONFLICT' }));
    getPackage.mockReturnValueOnce(response.promise);
    store.openDelayRescue();
    await Promise.resolve();
    expect(bookingStore.getState().delay.status).toBe('version_conflict');
    await store.loadPackage('b');
    response.resolve({ status: 'FOUND', package: { id: 'a', version: 2 } });
    await Promise.resolve();

    expect(bookingStore.getState().result.response.package.id).toBe('b');
  });

  it('invalidates suggestions for an older unsuccessful search', async () => {
    const response = deferred();
    getTripAlternatives.mockReturnValueOnce(response.promise);
    const alternatives = store.loadAlternatives({ country: 'Japan' });
    await store.loadPackage('b');
    response.resolve({ suggestions: ['old result'] });
    await alternatives;

    expect(bookingStore.getState().alternatives).toMatchObject({ status: 'idle', data: null });
  });
});

describe('itinerary ripple', () => {
  const pkg = (id, ...names) => ({
    id, status: 'PLANNED', version: names.length, total_inr: names.length * 100,
    days: [{ date: '2027-04-11', events: names.map((name) => ({ kind: 'ATTRACTION', item_id: name, catalog_id: name, name })) }],
  });

  it('keeps selection and reopening quiet, even after editing a previous option', async () => {
    fillForm();
    await generatePackage();
    selectPackageOption.mockResolvedValueOnce({ status: 'FOUND', package: pkg('pkg-new', 'a', 'b') });
    await choosePackageOption('opt-1');
    expect(bookingStore.getState().itineraryRipple).toBeNull();

    store.commitClaraPackageResponse({ status: 'FOUND', package: pkg('pkg-new', 'a', 'b', 'c') });
    expect(bookingStore.getState().itineraryRipple.steps).toEqual({ 'ATTRACTION:c': 0 });
    backToOptions();
    const other = { status: 'FOUND', package: pkg('pkg-other', 'd', 'e') };
    selectPackageOption.mockResolvedValueOnce(other);
    await choosePackageOption('opt-2');
    expect(bookingStore.getState().result.packageId).toBe('pkg-other');
    expect(bookingStore.getState().itineraryRipple).toBeNull();

    getPackage.mockResolvedValueOnce(other);
    await store.loadPackage('pkg-other');
    expect(bookingStore.getState().itineraryRipple).toBeNull();
  });
});

describe('previewTour', () => {
  const day = (date, visits, city = 'Singapore') => ({ date, city, events: Array(visits).fill({ kind: 'ATTRACTION' }) });
  const reply = (reason) => ({ alternatives: [{ catalog_id: 'PRISM-walk', name: 'Food Walk',
    details: { supplier_offers: [{ offer_id: 'walk-1', supplier: 'Kaleido', unavailable_reason: reason }] } }] });

  const holiday = (...days) => ({ status: 'FOUND', package: { id: 'p', status: 'PLANNED', version: 4, days } });
  const tour = { offer_id: 'walk-1', destination: 'Singapore', date: '2027-04-10' };

  it('asks before using another day, and says what is in the way', async () => {
    getPackage.mockResolvedValueOnce(holiday(day('2027-04-10', 2), day('2027-04-11', 1), day('2027-04-12', 0), day('2027-04-13', 0, 'Bintan')));
    getPackageOptions.mockImplementation(async (_, { date }) => reply(date === '2027-04-10' ? 'This tour does not fit your day.' : null));
    previewPackageChange.mockImplementation(async (_, { additions: [{ date }] }) => date === '2027-04-10'
      ? { valid: false, violations: [{ message: 'That time is taken (Zoo 10:00–12:00).' }] } : { valid: true, preview_token: 't' });
    await store.loadPackage('p');
    await store.previewTour(tour);
    expect(previewPackageChange).toHaveBeenLastCalledWith('p', expect.objectContaining({ kind: 'ADD_ATTRACTIONS', base_version: 4,
      additions: [{ attraction_id: 'PRISM-walk', date: '2027-04-12', offer_id: 'walk-1' }] }));
    expect(bookingStore.getState().change).toMatchObject({ status: 'preview',
      target: { label: 'Not possible on Day 1. Add it to Day 3?', apply: 'Add to Day 3', note: 'That time is taken (Zoo 10:00–12:00).' } });
    expect(applyPackageChange).not.toHaveBeenCalled();

    getPackageOptions.mockImplementation(async () => reply('Too few places for your party.'));
    previewPackageChange.mockResolvedValue({ valid: false });
    await store.previewTour(tour);
    expect(bookingStore.getState().change).toMatchObject({ status: 'error', error: { message: 'Too few places for your party. No other day in Singapore works either.' } });
    expect(bookingStore.getState().change.target.seeDay).toBeUndefined();

    getPackageOptions.mockImplementation(async () => reply('This tour does not fit your day.'));
    previewPackageChange.mockResolvedValue({ valid: false, violations: [{ rule: 'R-ATT-8', message: 'That time is taken.' }] });
    await store.previewTour(tour);
    expect(bookingStore.getState().change).toMatchObject({ status: 'error', target: { seeDay: { date: '2027-04-10', number: 1 } },
      error: { message: expect.stringMatching(/^That time is taken\. No other day in Singapore works either\. Take a visit off Day 1/) } });
  });

  it('adds a tour that fits its day at once and lights it up, but asks when it goes over budget', async () => {
    getPackageOptions.mockResolvedValue(reply(null));
    getPackage.mockResolvedValue(holiday(day('2027-04-10', 0)));
    previewPackageChange.mockResolvedValue({ valid: true, preview_token: 't', over_budget_inr: 900 });
    await store.loadPackage('p');
    await store.previewTour(tour);
    expect(bookingStore.getState().change.status).toBe('preview');
    expect(applyPackageChange).not.toHaveBeenCalled();

    previewPackageChange.mockResolvedValue({ valid: true, preview_token: 't', over_budget_inr: 0 });
    const added = { kind: 'ATTRACTION', item_id: 'visit:PRISM-walk', catalog_id: 'PRISM-walk', display_details: { supplier_offer: { offer_id: 'walk-1' } } };
    applyPackageChange.mockResolvedValue(holiday({ ...day('2027-04-10', 0), day_number: 1, events: [added] }));
    await store.previewTour(tour);
    expect(applyPackageChange).toHaveBeenCalledWith('p', expect.objectContaining({ preview_token: 't' }));
    expect(bookingStore.getState().change.status).toBe('closed');
    expect(bookingStore.getState().claraHighlight).toMatchObject({ itemId: 'visit:PRISM-walk', kind: 'arrived', label: 'Added to Day 1' });
  });
});
