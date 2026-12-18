import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { PrismResults, PrismSearch } from './PrismDemo.jsx';
import { SupplierComparison, SupplierGroups } from './PrismSupplier.jsx';
import { prismStore, stopPrismRequests } from './prismState.js';

vi.mock('../../services/apiClient.js', () => ({
  request: vi.fn(),
}));

import { request } from '../../services/apiClient.js';

const basePreferences = {
  destination: 'Bali',
  start_date: '2027-04-10',
  days: 4,
  adults: 2,
  budget: 65000,
  interests: ['nature', 'culture', 'relaxation'],
  pace: 'relaxed',
  flexible_cancellation: true,
  min_quality: 3,
};

const hotelOffer = {
  id: 'h-fern-1',
  canonical_id: 'hotel-fern-ubud',
  name: 'Fern Garden Lodge',
  canonical_name: 'Fern Garden Lodge',
  supplier: 'Orbit Sample',
  destination: 'Bali',
  total_price: 4200,
  currency: 'INR',
  refundable: true,
  available: true,
  eligible: true,
  quality: 4.5,
  room: { name: 'Deluxe King', occupancy: 2 },
};

const closeHotel = {
  ...hotelOffer,
  id: 'h-close-1',
  canonical_id: 'hotel-close-ubud',
  name: 'Central Ubud Stay',
  canonical_name: 'Central Ubud Stay',
  total_price: 4600,
};

const expOffer = {
  id: 'e-ridge-1',
  canonical_id: 'exp-ridge-trek',
  name: 'Ridge Trail Walk',
  display_name: 'Ridge Trail Walk',
  supplier: 'Kaleido',
  total_price: 1800,
  currency: 'INR',
  refundable: true,
  available: true,
  eligible: true,
  quality: 4.6,
  transfers: true,
  interests: ['nature'],
};

const clearPlan = {
  id: 'plan-balanced-clear',
  label: 'Balanced',
  hotel: closeHotel,
  experiences: [expOffer],
  selection: { hotel_offer_id: closeHotel.id, experience_offer_ids: [expOffer.id], locked_offer_ids: [] },
  schedule: [{
    day: 1,
    date: '2027-04-10',
    events: [{ offer_id: expOffer.id, name: expOffer.name, start_minute: 540, end_minute: 660, travel_minutes: 30, transport_cost: 0 }],
  }],
  feasible: true,
  violations: [],
  metrics: { accommodation: 13800, activities: 3600, transport: 0, total: 17400, travel_minutes: 30, fit_score: 91.0 },
  score_breakdown: { interests: 25, quality: 18, budget: 13, pace: 15, cancellation: 10, reliability: 10 },
  explanations: ['Shorter transit plan.'],
  reality_check: {
    algorithm_version: 'reality-check-v1',
    schedule_fingerprint: 'fp-clear',
    status: 'clear',
    hard_violation_count: 0,
    soft_warning_count: 0,
    warnings: [],
    thresholds: { daily_travel_soft_min: 90, single_outing_travel_soft_min: 100, tight_chain_gap_min: 20, daily_walking_soft_m: 1800 },
    data_coverage: {
      weather: 'unavailable',
      weather_note: 'No weather forecast data is available for these dates; no forecast has been fabricated.',
      crowd: 'unavailable',
      activity_requirements: { covered_experiences: 1, total_experiences: 1 },
    },
  },
};

const warningPlan = {
  ...clearPlan,
  id: 'plan-budget-warn',
  label: 'Budget Optimized',
  hotel: hotelOffer,
  selection: { hotel_offer_id: hotelOffer.id, experience_offer_ids: [expOffer.id], locked_offer_ids: [] },
  schedule: [{
    day: 1,
    date: '2027-04-10',
    events: [{ offer_id: expOffer.id, name: expOffer.name, start_minute: 540, end_minute: 660, travel_minutes: 120, transport_cost: 0 }],
  }],
  metrics: { accommodation: 12600, activities: 3600, transport: 0, total: 16200, travel_minutes: 120, fit_score: 88.0 },
  reality_check: {
    algorithm_version: 'reality-check-v1',
    schedule_fingerprint: 'fp-warn',
    status: 'advisories_present',
    hard_violation_count: 0,
    soft_warning_count: 1,
    warnings: [{
      id: 'rc-warn-1',
      reason_code: 'EXCESSIVE_DAILY_TRANSIT',
      severity: 'soft_warning',
      category: 'comfort_advisory',
      overridable: true,
      day: 1,
      date: '2027-04-10',
      affected_offer_ids: [expOffer.id],
      title: 'Day 1: High daily travel time (120 min)',
      message: 'Day 1 involves ~120 min of estimated local transit, above your relaxed-pace comfort threshold of 90 min.',
      suggested_alternative: {
        plan_id: clearPlan.id,
        label: 'Balanced',
        total: 17400,
        travel_minutes: 30,
        reason: 'Switch to Balanced to reduce total estimated transit by 90 min (to 30 min).',
      },
    }],
    thresholds: { daily_travel_soft_min: 90, single_outing_travel_soft_min: 100, tight_chain_gap_min: 20, daily_walking_soft_m: 1800 },
    data_coverage: {
      weather: 'unavailable',
      weather_note: 'No weather forecast data is available for these dates; no forecast has been fabricated.',
      crowd: 'unavailable',
      activity_requirements: { covered_experiences: 1, total_experiences: 1 },
    },
  },
};

const demoPayload = {
  demo: true,
  disclaimer: 'Sample Bali ground package.',
  preferences: basePreferences,
  available_destinations: ['Bali'],
  supported_date_range: { min_date: '2027-04-01', max_date: '2027-04-30', reference_date: '2027-04-01' },
  status: 'FOUND',
  search_complete: true,
  optimality_scope: 'exact',
  hotel_groups: [
    { id: 'hotel-fern-ubud', name: 'Fern Garden Lodge', confidence: 0.99, evidence: [], offers: [hotelOffer] },
    { id: 'hotel-close-ubud', name: 'Central Ubud Stay', confidence: 0.99, evidence: [], offers: [closeHotel] },
  ],
  experience_groups: [{ id: 'exp-ridge-trek', name: 'Ridge Trail Walk', confidence: 0.99, evidence: [], offers: [expOffer] }],
  plans: [warningPlan, clearPlan],
  recommended: warningPlan,
  diagnostics: [],
};

const hotelContentPayload = {
  entity_type: 'hotel',
  canonical_id: 'hotel-fern-ubud',
  catalogue_revision: 4,
  canonical_name: 'Fern Garden Lodge',
  destination: 'Bali',
  address: 'Jalan Monkey Forest 18, Ubud',
  property_type: 'boutique',
  star_category: 4,
  check_in_time: '15:00',
  check_out_time: '11:00',
  grounded_summary: { text: 'Fern Garden Lodge is a 4-star boutique in Bali.', grounded_in_verified_facts_only: true },
  corroborating_suppliers: ['Orbit Sample', 'Maple Sample'],
  aliases: [{ alternate_name: 'Fern Lodge Ubud', normalized_alternate_name: 'fern lodge ubud', source: 'Hotel Direct', confidence: 0.99 }],
  property_amenities: {
    scope: 'property_level',
    room_guarantee_disclaimer: 'Property-level amenities describe shared hotel facilities and are not guaranteed inclusions for every room category or rate plan.',
    verified_available: [{ amenity_code: 'wi-fi', label: 'Wi-Fi', status: 'available', authoritative_source: 'Orbit Sample', confidence: 0.85, operator_verified: false }],
    conflicting: [{
      amenity_code: 'pool',
      label: 'Swimming Pool',
      status: 'conflicting',
      claims: [
        { source: 'Orbit Sample', claimed_status: 'available', weight: 0.72 },
        { source: 'Maple Sample', claimed_status: 'unavailable', weight: 0.72 },
      ],
    }],
    verified_unavailable: [],
    unknown: [],
  },
  room_specific_content: [{
    room_group_id: 'rg-deluxe-king',
    scope: 'room_specific',
    canonical_room_name: 'Deluxe King',
    normalized_bed: 'king',
    occupancy: 2,
    size_sqm: 34,
    room_amenities: ['Balcony'],
    rate_plan_meal_options: ['Breakfast included'],
  }],
  media_gallery: {
    has_verified_media: false,
    images: [],
    duplicates_suppressed_count: 1,
    placeholder: { active: true, reason: 'No licensed supplier photos available for this property; displaying neutral placeholder.' },
  },
};

describe('PRISM Feature #07 (Content Enrichment) & Feature #27 (Experience Reality Check)', () => {
  afterEach(() => {
    stopPrismRequests();
    cleanup();
  });

  beforeEach(() => {
    vi.resetAllMocks();
    prismStore.setState({ form: basePreferences, preferredAmenity: '', savedItinerary: null, notice: '', impactSummary: '' });
    request.mockImplementation((path) => {
      if (path === '/api/prism/demo') return Promise.resolve(demoPayload);
      if (path === '/api/prism/traveler-profiles') return Promise.resolve({ profiles: [] });
      if (path === '/api/prism/content/hotels/hotel-fern-ubud') return Promise.resolve(hotelContentPayload);
      if (path === '/api/prism/catalogue/hotels') {
        return Promise.resolve({ total: 1, items: [{ canonical_id: 'hotel-close-ubud', verified_amenities: ['pool'] }] });
      }
      return Promise.reject(new Error(`Unexpected request ${path}`));
    });
  });

  it('honours an excluded compact price after expansion and only previews eligible offers', async () => {
    const user = userEvent.setup();
    const excluded = { ...closeHotel, id: 'excluded', room_group_id: 'king', total_price: 4200, eligible: false, explanations: ['Pool unverified.'] };
    const groups = [
      { ...demoPayload.hotel_groups[0], from_price: null, unavailable_reason: 'Pool unverified.' },
      { ...demoPayload.hotel_groups[1], offers: [excluded, { ...closeHotel, room_group_id: 'king' }] },
    ];
    const view = render(<SupplierGroups kind="hotel" groups={groups} plan={clearPlan} />);
    expect(screen.getByText(/Pool unverified/)).toBeTruthy();
    expect(screen.queryByText(/From ₹4,200/)).toBeNull();
    expect(screen.getByText(/From ₹4,600 per room per night/)).toBeTruthy();
    request.mockResolvedValueOnce({ total: 1, items: [{ canonical_id: hotelOffer.canonical_id }] });
    await user.type(screen.getByRole('searchbox', { name: 'Filter hotels' }), 'Fern');
    expect(await screen.findByText('Fern Garden Lodge')).toBeTruthy();
    expect(screen.queryByText('Central Ubud Stay')).toBeNull();
    view.rerender(<SupplierComparison kind="hotel" group={groups[1]} plan={clearPlan} />);
    expect(screen.getByText('Unavailable for selection')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Preview ripple/ })).toBeNull();
  });

  it('retries a failed lookup and fetches only requested pages in server order, even above 100 matches', async () => {
    const user = userEvent.setup();
    const others = Array.from({ length: 9 }, (_, i) => ({ id: `other-${i}`, name: `Hotel ${i}` }));
    const groups = [...demoPayload.hotel_groups, ...others];
    request.mockRejectedValueOnce(new Error('Network unavailable'))
      .mockResolvedValueOnce({ total: 101, items: [...others, groups[0]].map(({ id }) => ({ canonical_id: id })) })
      .mockResolvedValueOnce({ total: 101, items: [{ canonical_id: closeHotel.canonical_id, min_price_inr: 50 }] });
    render(<SupplierGroups kind="hotel" groups={groups} plan={clearPlan} />);
    await user.selectOptions(screen.getByLabelText('Verified amenity filter'), 'pool');
    expect(await screen.findByRole('alert')).toBeTruthy();
    expect(screen.queryByText(/No supplier offers match/)).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('Page 1 of 11')).toBeTruthy();
    expect(screen.getAllByRole('listitem')[0].textContent).toContain('Hotel 0');
    expect(request.mock.calls).toHaveLength(2);
    await user.click(screen.getByRole('button', { name: 'Next' }));
    expect(await screen.findByText('Central Ubud Stay')).toBeTruthy();
    expect(screen.getByText(/From ₹4,600 per room per night/)).toBeTruthy();
    expect(screen.queryByText('Fern Garden Lodge')).toBeNull();
    expect(request.mock.calls.map(([, options]) => options.query.offset)).toEqual([0, 0, 10]);
    await user.type(screen.getByRole('searchbox'), 'Central');
    expect(await screen.findByText('Central Ubud Stay')).toBeTruthy();
    expect(request.mock.calls.at(-1)[1].query).toEqual({
      destination: 'Bali', q: 'Central', amenity: 'pool', ids_only: true, limit: 10, offset: 0,
    });
  });

  it('debounces experience search, ignores stale responses and flags groups outside the dated discovery', async () => {
    const user = userEvent.setup();
    let finish;
    request.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }))
      .mockResolvedValueOnce({ total: 2, items: [{ experience_group_id: expOffer.canonical_id }, { experience_group_id: 'new' }] });
    render(<SupplierGroups kind="experience" groups={demoPayload.experience_groups} plan={clearPlan} />);
    const input = screen.getByRole('searchbox');
    await user.type(input, 'Kaleido');
    await waitFor(() => expect(request).toHaveBeenCalledTimes(1));
    const [path, { query, signal }] = request.mock.calls[0];
    expect(path).toBe('/api/prism/catalogue/experiences');
    expect(query).toEqual({ destination: 'Bali', q: 'Kaleido', ids_only: true, limit: 10, offset: 0 });
    await user.clear(input);
    expect(signal.aborted).toBe(true);
    await user.type(input, 'Ridge');
    expect(await screen.findByText(/catalogue changed/)).toBeTruthy();
    await act(async () => { finish({ total: 0, items: [] }); });
    expect(screen.getByText('Ridge Trail Walk')).toBeTruthy();
    expect(request).toHaveBeenCalledTimes(2);
  });

  it('loads lazy hotel enrichment with placeholder, conflicting amenities, room separation, and caches reopen (AC-07.01..03)', async () => {
    const user = userEvent.setup();
    render(<><PrismSearch /><PrismResults /></>);
    await screen.findByRole('heading', { name: '4 days in Bali' });

    // Content enrichment MUST NOT be fetched until user opens it (Playbook §6)
    expect(request.mock.calls.some(([p]) => p.startsWith('/api/prism/content/'))).toBe(false);

    await user.click(screen.getByRole('button', { name: 'Property details & amenities' }));
    const dialog = await screen.findByRole('dialog', { name: 'Fern Garden Lodge' });

    // Placeholder + duplicate suppression + conflicting amenity + strict property vs room separation
    expect(within(dialog).getByText(/Sample property placeholder/)).toBeTruthy();
    expect(within(dialog).getByText(/1 duplicate photo suppressed/)).toBeTruthy();
    expect(within(dialog).getByText(/Unresolved conflicting supplier claims/)).toBeTruthy();
    expect(within(dialog).getByText(/Orbit Sample says available vs Maple Sample says unavailable/)).toBeTruthy();
    expect(within(dialog).getByText(/not guaranteed inclusions for every room/i)).toBeTruthy();
    expect(within(dialog).getByText(/Room features: Balcony/)).toBeTruthy();

    // Closing and reopening hits client cache with ZERO extra HTTP requests!
    await user.click(within(dialog).getByRole('button', { name: 'Done' }));
    await user.click(screen.getByRole('button', { name: 'Property details & amenities' }));
    expect(request.mock.calls.filter(([p]) => p === '/api/prism/content/hotels/hotel-fern-ubud')).toHaveLength(1);
    await user.click(screen.getByRole('button', { name: 'Done' }));

    // Verified amenity filter in Supplier X-Ray hotel browse (FR-07.04)
    await user.click(screen.getByRole('button', { name: 'Browse hotels' }));
    const xray = await screen.findByRole('dialog', { name: 'Supplier X-Ray' });
    await user.selectOptions(within(xray).getByLabelText('Verified amenity filter'), 'pool');
    expect(await within(xray).findByText('Central Ubud Stay')).toBeTruthy();
    expect(within(xray).queryByText('Fern Garden Lodge')).toBeNull();
  });

  it('shows Reality Check zero-fabrication weather coverage, soft warning override, and grounded feasible switch (AC-27.01..03)', async () => {
    const user = userEvent.setup();
    render(<><PrismSearch /><PrismResults /></>);
    await screen.findByRole('heading', { name: '4 days in Bali' });

    // Explicit weather coverage notice (AC-27.02) and soft comfort warning
    expect(screen.getByText(/Weather: Unavailable \(not fabricated\)/)).toBeTruthy();
    expect(screen.getByText('Day 1: High daily travel time (120 min)')).toBeTruthy();

    // Traveler can acknowledge & restore soft comfort warning (FR-27.04)
    await user.click(screen.getByRole('button', { name: 'Acknowledge warning' }));
    expect(screen.queryByText('Day 1: High daily travel time (120 min)')).toBeNull();
    expect(screen.getByText(/1 soft advisory acknowledged/)).toBeTruthy();
    await user.click(screen.getByRole('button', { name: 'Show acknowledged' }));
    expect(screen.getByText('Day 1: High daily travel time (120 min)')).toBeTruthy();

    // Switching to grounded feasible alternative resolves warning dynamically (AC-27.03)
    await user.click(screen.getByRole('button', { name: 'Switch to Balanced' }));
    expect(await screen.findByText(/Practicality clear/)).toBeTruthy();
    expect(screen.queryByText('Day 1: High daily travel time (120 min)')).toBeNull();
  });

  it('never labels broken local media as licensed external asset and falls back cleanly to placeholder (Audit B2 / AC-07.02)', async () => {
    request.mockImplementation((path) => {
      if (path === '/api/prism/demo') return Promise.resolve(demoPayload);
      if (path === '/api/prism/traveler-profiles') return Promise.resolve({ profiles: [] });
      if (path === '/api/prism/content/hotels/hotel-fern-ubud') {
        return Promise.resolve({
          ...hotelContentPayload,
          media_gallery: {
            has_verified_media: true,
            duplicates_suppressed_count: 0,
            images: [
              {
                media_id: 'm-broken-local',
                serve_url: null,
                is_local_asset: false,
                is_external_reference: false,
                media_type: 'photo',
                verification_status: 'verified',
                license_info: 'project_demo_attribution',
              },
              {
                media_id: 'm-ext-ref',
                serve_url: null,
                is_local_asset: false,
                is_external_reference: true,
                media_type: 'photo',
                verification_status: 'verified',
                license_info: 'supplier_licensed',
              },
            ],
            placeholder: null,
          },
        });
      }
      return Promise.reject(new Error(`Unexpected request ${path}`));
    });

    const user = userEvent.setup();
    render(<><PrismSearch /><PrismResults /></>);
    await screen.findByRole('heading', { name: '4 days in Bali' });

    await user.click(screen.getByRole('button', { name: 'Property details & amenities' }));
    const dialog = await screen.findByRole('dialog', { name: 'Fern Garden Lodge' });

    // Non-external missing asset MUST render placeholder (NOT misleading external reference text)
    expect(within(dialog).getByText(/Sample property placeholder/)).toBeTruthy();
    // Genuine external reference still renders external label once
    expect(within(dialog).getAllByText(/Licensed external asset reference/)).toHaveLength(1);
  });
});
