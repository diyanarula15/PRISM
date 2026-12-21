import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { PrismResults, PrismSearch } from './PrismDemo.jsx';
import { applyPrismLiveFill, undoPrismLiveFill } from './prismState.js';
import { buildPrismHandoffUrl } from '../format.js';
import { request } from '../../services/apiClient.js';

vi.mock('../../services/apiClient.js', () => ({ request: vi.fn() }));

const preferences = {
  destination: 'Bali', start_date: '2027-04-10', days: 4, adults: 2, budget: 65000,
  interests: ['nature', 'culture', 'relaxation'], pace: 'balanced', flexible_cancellation: true, min_quality: 3,
};

const hotel = {
  id: 'teak-ubud-direct-flex', name: 'Ubud Teak Boutique Hotel', supplier: 'Direct', room_group_id: 'deluxe-king',
  room: { name: 'Deluxe King', occupancy: 2 }, total_price: 4140, taxes: 340, mandatory_fees: 0,
  available: true, eligible: true, refundable: true, cancellation: 'Free cancellation', payment: 'At the hotel',
};
const alternateRate = {
  ...hotel, id: 'teak-ubud-maple-king', supplier: 'Maple', total_price: 4500, refundable: false,
  cancellation: 'No refunds', payment: 'Prepay',
};
const unknownRate = {
  ...hotel, id: 'teak-ubud-orbit-unverified', supplier: 'Orbit', total_price: null, refundable: null, payment: null,
};
const alternateHotel = {
  ...hotel, id: 'fern-ubud-maple-saver', name: 'Fern Garden Lodge', supplier: 'Maple', total_price: 3090,
};
const monkeyForest = {
  id: 'monkey-forest-gate', name: 'Sacred Monkey Forest Sanctuary', supplier: 'Direct', total_price: 600,
  available: true, eligible: true, start_minute: 540, end_minute: 900, duration_minutes: 90, transfers: false, guide: false,
};
const privateForest = {
  ...monkeyForest, id: 'monkey-forest-private', name: 'Private Monkey Forest tour', supplier: 'Maple',
  total_price: 2300, transfers: true, guide: true,
};

function option(label, stay, experience, total, overrides = {}) {
  return {
    id: `${stay.id}-${experience.id}`, label, hotel: stay, experiences: [experience],
    selection: { hotel_offer_id: stay.id, experience_offer_ids: [experience.id], locked_offer_ids: [] },
    schedule: [{
      day: 1, date: preferences.start_date, events: [{
        offer_id: experience.id, name: experience.name, start_minute: 540, end_minute: 630,
        travel_minutes: 20, transport_cost: 200,
      }],
    }, { day: 2, date: '2027-04-11', events: [] }],
    metrics: { accommodation: 3 * stay.total_price, activities: 2 * experience.total_price, transport: 200,
      total, travel_minutes: 20, fit_score: 89.93 },
    feasible: true, violations: [], score_breakdown: { interests: 30 },
    explanations: ['This plan includes a nature visit.'], ...overrides,
  };
}

const balanced = option('Balanced', hotel, monkeyForest, 13820);
const budget = option('Budget Optimized', alternateHotel, monkeyForest, 10670);
const revisedHotel = option('Selected Plan', alternateRate, monkeyForest, 14900);
const revisedExperience = option('Balanced alternative', hotel, privateForest, 17220);

const discovery = {
  demo: true, preferences, plans: [budget, balanced], recommended: balanced, diagnostics: [],
  hotel_groups: [
    { id: 'teak', name: hotel.name, confidence: 0.99, evidence: ['Matching address'], offers: [hotel, alternateRate, unknownRate] },
    { id: 'fern', name: alternateHotel.name, confidence: 1, evidence: [], offers: [alternateHotel] },
  ],
  experience_groups: [{
    id: 'forest', name: monkeyForest.name, confidence: 0.96, evidence: ['Same attraction'], offers: [monkeyForest, privateForest],
    relations: [{ offer_id: privateForest.id, classification: 'different_inclusions', evidence: ['Adds a guide and transfers'] }],
  }],
};

const rippleResponse = (before, after, alternatives = []) => ({
  before, after, alternatives,
  delta: Object.fromEntries(Object.keys(before.metrics).map((key) => [key,
    after.metrics[key] == null ? null : after.metrics[key] - before.metrics[key]])),
  explanations: ['Changes use the selected sample offers.'],
});

async function openDemo() {
  const user = userEvent.setup();
  render(<><PrismSearch /><PrismResults /></>);
  await screen.findByRole('heading', { name: '4 days in Bali' });
  return user;
}

beforeEach(() => {
  request.mockReset();
  request.mockImplementation(async (path, options) => {
    if (path === '/api/prism/demo') return discovery;
    if (path === '/api/prism/discover') {
      options.onHeaders?.(new Headers({ 'X-PRISM-Stay-Source': 'cached', 'X-PRISM-Stay-Checked-At': '2027-04-09T11:42:00Z' }));
      return { ...discovery, preferences: options.body };
    }
    throw new Error(`Unexpected request ${path}`);
  });
});

afterEach(cleanup);

describe('PRISM demo', () => {
  it('previews the selected sightseeing offer against the correct stay and flags a different visit date', async () => {
    const user = userEvent.setup();
    window.history.replaceState(null, '', '/?demo=prism&destination=Bali&experience_group=forest&experience_offer=monkey-forest-private&experience_date=2027-04-13');
    try {
      request.mockImplementation(async (path, options) => {
        if (path === '/api/prism/destinations') return { supported_date_range: { min_date: '2027-04-01', max_date: '2027-04-13' } };
        if (path === '/api/prism/discover') return {
          ...discovery, preferences: options.body,
          experience_groups: [{ id: 'forest', name: monkeyForest.name, offer_ids: [monkeyForest.id, privateForest.id] }],
        };
        if (path === '/api/prism/groups/forest/offers') return discovery.experience_groups[0];
        if (path === '/api/prism/ripple') return rippleResponse(balanced, revisedExperience, [budget]);
        if (path === '/api/prism/demo') return discovery;
        throw new Error(`Unexpected request ${path}`);
      });
      render(<PrismResults />);
      const preview = await screen.findByRole('dialog', { name: 'Ripple Preview' }, { timeout: 4000 });
      expect(await within(preview).findByText(/visit moved from 13 Apr 2027 to 10 Apr 2027/)).toBeTruthy();
      expect(within(preview).getByText(/does not include your selected offer/)).toBeTruthy();
      expect(request).toHaveBeenCalledWith('/api/prism/ripple', expect.objectContaining({
        body: { preferences: { ...preferences, required_amenities: [] }, selection: balanced.selection,
          change_kind: 'experience', replace_offer_id: monkeyForest.id, offer_id: privateForest.id },
      }));
      const pick = screen.getByRole('region', { name: 'Your sightseeing pick' });
      expect(pick.textContent).toMatch(/does not include/);
      await user.click(within(preview).getByRole('button', { name: 'Apply change' }));
      expect(pick.textContent).toMatch(/visit moved from 13 Apr 2027 to 10 Apr 2027/);
      expect(request.mock.calls.filter(([path]) => path.endsWith('/ripple'))).toHaveLength(1);
      expect(request.mock.calls.some(([path]) => path.includes('/itineraries'))).toBe(false);
      await user.click(screen.getByRole('button', { name: 'Reset search' }));
      expect(window.location.search).toBe('?demo=prism');
      expect(screen.queryByRole('region', { name: 'Your sightseeing pick' })).toBeNull();
    } finally {
      window.history.replaceState(null, '', '/');
    }
  });

  it.each([['missing', /selected offer is unavailable/], [monkeyForest.id, /selected offer is scheduled/]])(
    'does not preview an unavailable or already scheduled sightseeing choice (%s)', async (id, note) => {
      window.history.replaceState(null, '', `/?demo=prism&destination=Bali&experience_group=forest&experience_offer=${id}`);
      try {
        render(<PrismResults />);
        expect(await screen.findByText(note, {}, { timeout: 4000 })).toBeTruthy();
        expect(request.mock.calls.some(([path]) => path.endsWith('/ripple'))).toBe(false);
      } finally {
        window.history.replaceState(null, '', '/');
      }
    },
  );

  it('submits personalized dates and preferences, selects a scenario, and resets from the server', async () => {
    const user = await openDemo();
    const calendar = screen.getByRole('button', { name: 'First day' });
    await user.click(calendar);
    await user.click(screen.getByRole('button', { name: '14 April 2027' }));
    for (const [label, value] of [['Days', '5'], ['Adults', '3'], ['Trip budget (₹)', '27500']]) {
      const field = screen.getByLabelText(label);
      await user.clear(field);
      await user.type(field, value);
    }
    await user.click(screen.getByLabelText('Relaxation'));
    await user.click(screen.getByLabelText('Adventure'));
    await user.selectOptions(screen.getByLabelText('Pace'), 'active');
    await user.click(screen.getByLabelText('Prefer flexible cancellation'));
    await user.click(screen.getByRole('button', { name: 'Find Bali holidays' }));

    expect(await screen.findByRole('heading', { name: '5 days in Bali' })).toBeTruthy();
    expect(screen.getByText(/Cached TBO staging search/)).toBeTruthy();
    expect(request).toHaveBeenCalledWith('/api/prism/discover', expect.objectContaining({
      headers: { 'X-PRISM-Search': '1' },
      method: 'POST', body: { ...preferences, start_date: '2027-04-14', days: 5, adults: 3, budget: 27500,
        interests: ['nature', 'culture', 'adventure'], pace: 'active', flexible_cancellation: false },
    }));
    await user.click(screen.getByRole('button', { name: 'Select Budget Optimized' }));
    expect(screen.getByRole('heading', { name: alternateHotel.name })).toBeTruthy();

    await user.click(within(screen.getByRole('form')).getByRole('button', { name: 'Reset search' }));
    expect(await screen.findByRole('heading', { name: '4 days in Bali' })).toBeTruthy();
    expect(screen.queryByText(/Cached TBO staging search/)).toBeNull();
    expect(request.mock.calls.filter(([path]) => path === '/api/prism/demo')).toHaveLength(2);
    expect(screen.getByRole('button', { name: 'Select Balanced' }).getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByLabelText('Trip budget (₹)').value).toBe('65000');
  });

  it('preserves all required amenities across handoff, retry, voice fill, undo and manual removal', async () => {
    const user = userEvent.setup();
    const url = buildPrismHandoffUrl({ destination: 'Dubai', amenities: ['pool', 'gym'] });
    window.history.replaceState(null, '', url);
    try {
      let rejectSearch;
      request.mockImplementation(async (path, options) => {
        if (path !== '/api/prism/discover') return {};
        if (!rejectSearch) return new Promise((_, reject) => { rejectSearch = reject; });
        return { ...discovery, preferences: options.body };
      });
      render(<><PrismSearch /><PrismResults /></>);
      expect(screen.getByText('Finding Dubai holidays…')).toBeTruthy();
      rejectSearch(new Error('Temporary failure'));
      expect(await screen.findByText('Could not load Dubai holidays')).toBeTruthy();
      await user.click(screen.getByRole('button', { name: 'Try again' }));
      expect(await screen.findByText('4 days in Dubai')).toBeTruthy();
      const submissions = () => request.mock.calls
        .filter(([path]) => path === '/api/prism/discover')
        .map(([, options]) => options.body.required_amenities);
      expect(submissions()).toEqual([['pool', 'fitness'], ['pool', 'fitness']]);

      const form = within(screen.getByRole('form'));
      await user.click(form.getByText(/Required hotel amenities/));
      act(() => { applyPrismLiveFill({ patch: { amenities: ['spa', 'parking', 'pool'] } }); });
      for (const name of ['Pool', 'Gym', 'Spa', 'Parking']) expect(form.getByLabelText(name).checked).toBe(true);
      act(() => { undoPrismLiveFill(); });
      expect(form.getByLabelText('Spa').checked).toBe(false);
      await user.click(form.getByLabelText('Gym'));
      await user.click(form.getByRole('button', { name: 'Find Dubai holidays' }));
      expect(submissions().at(-1)).toEqual(['pool']);
    } finally {
      window.history.replaceState(null, '', '/');
    }
  });

  it('shows comparable rates, traps keyboard focus, and applies a feasible change with locks', async () => {
    const user = await openDemo();
    await user.click(screen.getByRole('button', { name: `Lock experience: ${monkeyForest.name}` }));
    const opener = within(document.querySelector('.prism-stay')).getByRole('button', { name: /^Swap & preview ripple:/ });
    await user.click(opener);
    const drawer = await screen.findByRole('dialog', { name: 'Supplier X-Ray' }, { timeout: 4000 });
    await user.tab();
    expect(document.activeElement).toBe(within(drawer).getByRole('button', { name: 'Close' }));
    await user.tab({ shift: true });
    expect(document.activeElement).toBe(within(drawer).getByRole('button', { name: 'Browse all hotels' }));
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.activeElement).toBe(opener);

    await user.click(opener);
    const table = screen.getByRole('table', { name: 'Deluxe King' });
    expect(within(table).getByRole('rowheader', { name: 'Total per room per night' })).toBeTruthy();
    expect(within(table).getAllByText('Not provided').length).toBeGreaterThan(0);
    expect(within(table).queryByRole('button', { name: /Orbit/ })).toBeNull();
    request.mockResolvedValueOnce(rippleResponse(balanced, revisedHotel));
    await user.click(within(table).getByRole('button', { name: /Preview ripple: hotel change.*Maple/ }));

    const preview = await screen.findByRole('dialog', { name: 'Ripple Preview' });
    await user.click(within(preview).getByText('View detailed impact'));
    expect(await within(preview).findByRole('table', { name: 'Before and after' })).toBeTruthy();
    expect(within(preview).getAllByText('+₹1,080').length).toBeGreaterThan(0);
    expect(request).toHaveBeenLastCalledWith('/api/prism/ripple', expect.objectContaining({
      method: 'POST', body: { preferences, selection: { ...balanced.selection, locked_offer_ids: [monkeyForest.id] },
        change_kind: 'hotel', offer_id: alternateRate.id },
    }));
    await user.click(within(preview).getByRole('button', { name: 'Apply change' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByText('Change applied to your Bali trip.')).toBeTruthy();
    expect(await screen.findByText('₹14,900', {}, { timeout: 2500 })).toBeTruthy();
    expect(screen.getByRole('button', { name: `Lock experience: ${monkeyForest.name}` }).getAttribute('aria-pressed')).toBe('true');
  });

  it('shows the attempted replacement and missing metrics, and only applies a feasible alternative', async () => {
    const user = await openDemo();
    const previousOverflow = document.body.style.overflow;
    const attempted = {
      ...revisedExperience, feasible: false, violations: ['The requested experience does not fit its time window.'],
      metrics: { ...revisedExperience.metrics, transport: null, total: null, travel_minutes: null },
    };
    request.mockResolvedValueOnce(rippleResponse(balanced, attempted, [revisedExperience]));
    await user.click(screen.getByRole('button', { name: `Swap & preview ripple: ${monkeyForest.name}` }));
    const supplier = await screen.findByRole('dialog', { name: 'Supplier X-Ray' });
    expect(document.body.style.overflow).toBe('hidden');
    screen.getByRole('button', { name: 'Edit trip' }).focus();
    expect(document.activeElement).toBe(supplier);
    expect(within(supplier).getByText('Same core experience, different inclusions')).toBeTruthy();
    await user.click(within(supplier).getByRole('button', { name: /Preview ripple: replacement.*Maple/ }));

    const preview = await screen.findByRole('dialog', { name: 'Ripple Preview' });
    expect(await within(preview).findByText('The requested experience does not fit its time window.')).toBeTruthy();
    expect(within(preview).getAllByText('Not provided').length).toBeGreaterThan(0);
    expect(within(preview).getByRole('button', { name: 'Apply change' }).disabled).toBe(true);
    expect(request).toHaveBeenLastCalledWith('/api/prism/ripple', expect.objectContaining({
      body: expect.objectContaining({ change_kind: 'experience', replace_offer_id: monkeyForest.id, offer_id: privateForest.id }),
    }));
    await user.click(within(preview).getByRole('button', { name: /Apply Balanced alternative/ }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.activeElement?.id).toBe('holiday');
    expect(document.body.style.overflow).toBe(previousOverflow);
    expect(screen.getByText('Balanced alternative applied.')).toBeTruthy();
    expect(screen.getByText(privateForest.name)).toBeTruthy();
  });

  it('shows loading and search failures, and retries an empty result with server diagnostics', async () => {
    const user = userEvent.setup();
    let fail;
    request.mockImplementationOnce(() => new Promise((_, reject) => { fail = reject; }));
    render(<><PrismSearch /><PrismResults /></>);
    expect(screen.getByRole('status').textContent).toMatch(/Checking supplier offers/);
    fail(new Error('Sample offers could not be loaded.'));
    expect(await screen.findByRole('alert')).toBeTruthy();
    request.mockResolvedValueOnce({ ...discovery, recommended: null, plans: [], diagnostics: ['No sample plan meets the budget.'] });
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('heading', { name: 'No feasible Bali plan' })).toBeTruthy();
    expect(screen.getByText('No sample plan meets the budget.')).toBeTruthy();
    await waitFor(() => expect(document.activeElement?.id).toBe('holiday'));
  });

  it('keeps a capped search distinct from a completed infeasible search', async () => {
    const user = userEvent.setup();
    const diagnostic = 'The sample search stopped after the combination limit.';
    request.mockResolvedValueOnce({
      ...discovery, status: 'SEARCH_INCOMPLETE', search_complete: false,
      recommended: null, plans: [], diagnostics: [diagnostic],
    });
    render(<><PrismSearch /><PrismResults /></>);
    expect(await screen.findByRole('heading', { name: 'Search incomplete' })).toBeTruthy();
    expect(screen.getByText(diagnostic)).toBeTruthy();
    expect(screen.queryByRole('heading', { name: 'No feasible Bali plan' })).toBeNull();
    const results = screen.getByRole('region', { name: 'Search incomplete' });
    expect(within(results).getByRole('button', { name: 'Reset search' })).toBeTruthy();
    await user.click(within(results).getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('heading', { name: '4 days in Bali' })).toBeTruthy();
    expect(request.mock.calls.filter(([path]) => path === '/api/prism/demo')).toHaveLength(2);
  });

  it('discards a superseded search and keeps the reset baseline', async () => {
    const user = await openDemo();
    let completeSearch;
    request.mockImplementationOnce(() => new Promise((resolve) => { completeSearch = resolve; }));
    await user.click(screen.getByRole('button', { name: 'Find Bali holidays' }));
    const searchSignal = request.mock.calls.at(-1)[1].signal;
    await user.click(within(screen.getByRole('form')).getByRole('button', { name: 'Reset search' }));
    expect(searchSignal.aborted).toBe(true);
    await screen.findByRole('heading', { name: '4 days in Bali' });
    await act(async () => completeSearch({ ...discovery, preferences: { ...preferences, days: 7 } }));
    expect(screen.queryByRole('heading', { name: '7 days in Bali' })).toBeNull();
    expect(within(screen.getByRole('complementary', { name: 'Price and preference fit' })).getByText('₹13,820')).toBeTruthy();
  });

  it('does not replay an earlier search focus when returning to PRISM', async () => {
    const user = userEvent.setup();
    const demo = render(<><PrismSearch /><PrismResults /></>);
    await screen.findByRole('heading', { name: '4 days in Bali' });
    await user.click(screen.getByRole('button', { name: 'Find Bali holidays' }));
    await waitFor(() => expect(document.activeElement?.id).toBe('holiday'));
    demo.unmount();

    render(<><PrismSearch /><PrismResults /></>);
    await screen.findByRole('heading', { name: '4 days in Bali' });
    expect(document.activeElement?.id).not.toBe('holiday');
  });

  it('ignores a dismissed preview that resolves after a newer preview', async () => {
    const user = await openDemo();
    let completeOldPreview;
    request.mockImplementationOnce(() => new Promise((resolve) => { completeOldPreview = resolve; }));
    await user.click(within(document.querySelector('.prism-stay')).getByRole('button', { name: /^Swap & preview ripple:/ }));
    const oldChange = screen.getByRole('button', { name: /Preview ripple: hotel change.*Maple/ });
    await user.click(oldChange);
    const previewSignal = request.mock.calls.at(-1)[1].signal;
    await user.click(screen.getByRole('button', { name: 'Back to supplier offers' }));
    expect(previewSignal.aborted).toBe(true);
    expect(document.activeElement).toBe(oldChange);

    const revised = { ...revisedHotel, metrics: { ...revisedHotel.metrics, fit_score: 89.97 } };
    request.mockResolvedValueOnce(rippleResponse(balanced, revised));
    await user.click(oldChange);
    const dialog = await screen.findByRole('dialog', { name: 'Ripple Preview' });
    await user.click(within(dialog).getByText('View detailed impact'));
    const table = await within(dialog).findByRole('table', { name: 'Before and after' });
    const row = within(table).getByRole('row', { name: /Preference fit/ });
    expect(row.textContent).toBe('Preference fit89.93 / 10089.97 / 100+0.04 pts');
    await act(async () => completeOldPreview(rippleResponse(balanced, budget)));
    expect(row.textContent).toBe('Preference fit89.93 / 10089.97 / 100+0.04 pts');
    await user.click(within(dialog).getByRole('button', { name: 'Apply change' }));
    expect(await screen.findByText('₹14,900', {}, { timeout: 2500 })).toBeTruthy();
  });

  it('keeps keyboard focus in the drawer when retrying a failed preview', async () => {
    const user = await openDemo();
    request.mockRejectedValueOnce(new Error('Preview temporarily unavailable.'));
    const opener = within(document.querySelector('.prism-stay')).getByRole('button', { name: /^Swap & preview ripple:/ });
    await user.click(opener);
    const offer = screen.getByRole('button', { name: /Preview ripple: hotel change.*Maple/ });
    await user.click(offer);
    expect(await screen.findByRole('alert')).toBeTruthy();

    let completePreview;
    request.mockImplementationOnce(() => new Promise((resolve) => { completePreview = resolve; }));
    const retry = screen.getByRole('button', { name: 'Retry preview' });
    retry.focus();
    await user.keyboard('{Enter}');
    const drawer = await screen.findByRole('dialog', { name: 'Ripple Preview' });
    expect(document.activeElement).toBe(within(drawer).getByRole('heading', { name: 'Ripple Preview' }));
    await act(async () => completePreview(rippleResponse(balanced, revisedHotel)));
    expect(document.activeElement).toBe(within(drawer).getByRole('heading', { name: 'Ripple Preview' }));

    await user.click(within(drawer).getByRole('button', { name: 'Back to supplier offers' }));
    expect(document.activeElement).toBe(offer);
    await user.keyboard('{Escape}');
    expect(document.activeElement).toBe(opener);
  });

  it('loads persisted catalogue provenance lazily when the traveler expands the disclosure', async () => {
    const user = await openDemo();
    expect(request.mock.calls.some(([path]) => path === '/api/prism/catalogue/status')).toBe(false);
    request.mockResolvedValueOnce({
      storage: 'sqlite',
      catalogue_revision: 3,
      data_modes: ['sample_fixture'],
      counts: {
        canonical_properties: 4,
        room_groups: 7,
        experience_groups: 6,
        active_hotel_offers: 11,
        active_experience_offers: 10,
        offer_versions: 21,
        quarantined_records: 0,
        saved_itineraries: 1,
      },
    });
    await user.click(screen.getByText('Catalogue provenance & storage'));
    expect(await screen.findByText(/Sqlite \(rev 3\)/i)).toBeTruthy();
    expect(request).toHaveBeenLastCalledWith('/api/prism/catalogue/status', expect.objectContaining({}));
  });

  it('switches destinations dynamically and paginates large Supplier X-Ray directories', async () => {
    const user = await openDemo();
    const manyHotels = Array.from({ length: 14 }, (_, idx) => ({
      id: `kyoto-group-${idx}`,
      name: `Kyoto Ryokan ${idx + 1}`,
      confidence: 0.98,
      evidence: ['Address match'],
      offers: [{ ...hotel, id: `kyoto-h-${idx}`, name: `Kyoto Ryokan ${idx + 1}`, destination: 'Kyoto' }],
    }));
    const kyotoPlan = option('Balanced', manyHotels[0].offers[0], monkeyForest, 15200);
    request.mockResolvedValueOnce({
      ...discovery,
      available_destinations: ['Bali', 'Bangkok', 'Singapore', 'Dubai', 'Kyoto', 'Jaipur'],
      preferences: { ...preferences, destination: 'Kyoto' },
      plans: [kyotoPlan],
      recommended: kyotoPlan,
      hotel_groups: manyHotels,
    });

    await user.selectOptions(screen.getByLabelText('Destination'), 'Kyoto');
    await user.click(screen.getByRole('button', { name: 'Find Kyoto holidays' }));
    expect(await screen.findByRole('heading', { name: '4 days in Kyoto' })).toBeTruthy();

    await user.click(screen.getByRole('button', { name: 'Browse hotels' }));
    const drawer = await screen.findByRole('dialog', { name: 'Supplier X-Ray' });
    expect(within(drawer).getByText(/Page 1 of 2/)).toBeTruthy();
    expect(within(drawer).queryByText('Kyoto Ryokan 12')).toBeNull();
    await user.click(within(drawer).getByRole('button', { name: 'Next' }));
    expect(within(drawer).getByText('Kyoto Ryokan 12')).toBeTruthy();
  });

  it('supports compact discovery summaries and lazily fetches group offers on X-Ray open (O1)', async () => {
    const user = userEvent.setup();
    const compactDiscovery = {
      ...discovery,
      compact_groups: true,
      hotel_groups: [{
        id: 'teak',
        name: 'Ubud Teak Boutique Hotel',
        destination: 'Bali',
        confidence: 0.99,
        offer_count: 2,
        supplier_count: 2,
        suppliers: ['Direct', 'Maple'],
        from_price: 4200,
        best_score: 88,
        in_plan: true,
        offer_ids: [hotel.id, alternateRate.id, unknownRate.id],
        addresses: [hotel.address],
        aliases: [],
        offers_loaded: false,
      }],
      experience_groups: [{
        id: 'forest',
        name: 'Monkey Forest',
        destination: 'Bali',
        confidence: 1,
        offer_count: 1,
        supplier_count: 1,
        suppliers: ['Direct'],
        from_price: 1600,
        best_score: 80,
        in_plan: true,
        offer_ids: [monkeyForest.id],
        addresses: [],
        aliases: [],
        offers_loaded: false,
      }],
    };
    request.mockImplementation(async (path) => {
      if (path === '/api/prism/demo') return compactDiscovery;
      if (path === '/api/prism/groups/teak/offers') {
        return {
          ...discovery.hotel_groups[0],
          kind: 'hotel',
          offers_loaded: true,
        };
      }
      if (path === '/api/prism/itineraries') return { itineraries: [] };
      if (path === '/api/prism/traveler-profiles') return { profiles: [] };
      return {};
    });

    render(<><PrismSearch /><PrismResults /></>);
    expect(await screen.findByRole('heading', { name: '4 days in Bali' })).toBeTruthy();
    expect(request).toHaveBeenCalledWith(
      '/api/prism/demo',
      expect.objectContaining({ query: { compact: 'true' } }),
    );

    await user.click(within(document.querySelector('.prism-stay')).getByRole('button', { name: /^Swap & preview ripple:/ }));
    const drawer = await screen.findByRole('dialog', { name: 'Supplier X-Ray' });
    expect(await within(drawer).findByText('Maple')).toBeTruthy();
    expect(request).toHaveBeenCalledWith(
      '/api/prism/groups/teak/offers',
      expect.objectContaining({ query: expect.objectContaining({ kind: 'hotel', destination: 'Bali' }) }),
    );
  });
});
