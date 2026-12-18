import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { PrismResults, PrismSearch } from './PrismDemo.jsx';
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
  pace: 'balanced',
  flexible_cancellation: true,
  min_quality: 3,
};

const hotelOffer = {
  id: 'h-ubud-1',
  name: 'Ubud Garden Retreat',
  canonical_name: 'Ubud Garden Retreat',
  supplier: 'Atlas',
  total_price: 4200,
  currency: 'INR',
  refundable: true,
  cancellation: 'Free cancellation up to 48h',
  available: true,
  quality: 4.5,
  room: { name: 'Deluxe King', occupancy: 2 },
};

const expOffer = {
  id: 'e-temple-1',
  name: 'Tirta Empul Culture Walk',
  display_name: 'Tirta Empul Culture Walk',
  supplier: 'Kaleido',
  total_price: 1800,
  currency: 'INR',
  refundable: true,
  available: true,
  quality: 4.6,
  transfers: true,
  interests: ['culture', 'nature'],
};

function makePlan(label, total, fitScore, dnaActive = false) {
  return {
    id: `plan-${label.toLowerCase().replace(/\s+/g, '-')}`,
    label,
    hotel: hotelOffer,
    experiences: [expOffer],
    selection: {
      hotel_offer_id: hotelOffer.id,
      experience_offer_ids: [expOffer.id],
      locked_offer_ids: [],
    },
    schedule: [{
      day: 1,
      date: '2027-04-10',
      events: [{
        offer_id: expOffer.id,
        name: expOffer.name,
        start_minute: 540,
        end_minute: 720,
        travel_minutes: 30,
        transport_cost: 0,
      }],
    }],
    feasible: true,
    violations: [],
    metrics: {
      accommodation: total - 3600,
      activities: 3600,
      transport: 0,
      total,
      travel_minutes: 30,
      fit_score: fitScore,
    },
    score_breakdown: { interests: 25, quality: 18, budget: 12, pace: 14, cancellation: 10, reliability: 9 },
    travel_dna_summary: {
      active: dnaActive,
      algorithm_version: 'travel-dna-v1',
      score_meaning: 'Weighted preference-alignment index out of 100 (not a satisfaction probability).',
      weights_total: 100,
      hard_constraints_active: dnaActive ? ['Refundable offers only (hard constraint)'] : [],
      contributions: [
        { key: 'interests', label: 'Interest alignment', earned: 24, max_points: 25, detail: 'Weighted interests.' },
        ...(dnaActive ? [{ key: 'mobility_crowd', label: 'Walking & crowd fit', earned: 12.5, max_points: 14, detail: 'Matched walking tolerance.' }] : []),
      ],
    },
    explanations: ['Sample fit explanation.'],
  };
}

const baselinePlan = makePlan('Balanced', 16200, 88.5, false);

const demoPayload = {
  demo: true,
  disclaimer: 'Sample Bali ground package.',
  preferences: basePreferences,
  available_destinations: ['Bali', 'Kyoto'],
  supported_date_range: { min_date: '2027-04-01', max_date: '2027-04-30', reference_date: '2027-04-01' },
  status: 'FOUND',
  search_complete: true,
  optimality_scope: 'exact',
  hotel_groups: [{ id: 'hg-1', name: 'Ubud Garden Retreat', confidence: 0.99, evidence: [], offers: [hotelOffer] }],
  experience_groups: [{ id: 'eg-1', name: 'Tirta Empul Culture Walk', confidence: 0.99, evidence: [], offers: [expOffer] }],
  plans: [baselinePlan],
  recommended: baselinePlan,
  diagnostics: [],
};

describe('PRISM Feature #12 (Travel DNA) & Feature #23 (What-If Simulator)', () => {
  afterEach(() => {
    stopPrismRequests();
    cleanup();
  });

  beforeEach(() => {
    vi.resetAllMocks();
    prismStore.setState({
      form: basePreferences,
      savedItinerary: null,
      notice: '',
      impactSummary: '',
    });
    request.mockImplementation((path) => {
      if (path === '/api/prism/demo') return Promise.resolve(demoPayload);
      if (path === '/api/prism/traveler-profiles') return Promise.resolve({ profiles: [] });
      return Promise.reject(new Error(`Unexpected request ${path}`));
    });
  });

  it('supports Travel DNA hard constraints, soft provenance, save, and reset to neutral defaults', async () => {
    const user = userEvent.setup();
    render(<><PrismSearch /><PrismResults /></>);
    await screen.findByRole('heading', { name: '4 days in Bali' });

    // TravelDnaPanel is lazy-loaded (audit P2-1), so wait for its chunk instead of querying synchronously.
    await user.click(await screen.findByText('Customize Travel DNA'));
    expect(screen.getAllByText('Neutral default').length).toBeGreaterThanOrEqual(6);

    // Enable hard refundable constraint + adjust soft walking tolerance slider
    await user.click(screen.getByLabelText('Require refundable offers only'));
    const walkSlider = screen.getByLabelText('Walking tolerance');
    fireEvent.change(walkSlider, { target: { value: '20' } });
    expect(screen.getByText('20%')).toBeTruthy();
    expect(screen.getAllByText('Explicit').length).toBeGreaterThanOrEqual(1);

    const dnaPlan = makePlan('Balanced', 17400, 91.2, true);
    request.mockResolvedValueOnce({
      ...demoPayload,
      preferences: {
        ...basePreferences,
        travel_dna: {
          walking_tolerance: 0.2,
          hard_constraints: { require_refundable: true, wheelchair_accessible_only: false, max_walking_distance_m: null, max_daily_travel_minutes: null },
        },
      },
      plans: [dnaPlan],
      recommended: dnaPlan,
    });

    await user.click(screen.getByRole('button', { name: 'Find Bali holidays' }));
    expect(request).toHaveBeenCalledWith('/api/prism/discover', expect.objectContaining({
      method: 'POST',
      body: expect.objectContaining({
        travel_dna: expect.objectContaining({
          walking_tolerance: 0.2,
          hard_constraints: expect.objectContaining({ require_refundable: true }),
        }),
      }),
    }));

    // Verify Travel DNA transparency inside "Why this plan fits"
    await user.click(await screen.findByText(/Why this plan fits · Travel DNA/));
    expect(screen.getByText(/not a satisfaction probability/i)).toBeTruthy();
    expect(screen.getByText('Walking & crowd fit')).toBeTruthy();

    // Save custom Travel DNA profile
    request.mockResolvedValueOnce({
      profile_id: 'prof-custom-1234',
      profile_name: 'Gentle Explorer',
      profile_version: 1,
      travel_dna: { profile_id: 'prof-custom-1234', profile_version: 1, walking_tolerance: 0.2, hard_constraints: { require_refundable: true } },
    });
    request.mockResolvedValueOnce({ profiles: [] });
    fireEvent.change(screen.getByLabelText('Travel DNA profile name'), { target: { value: 'Gentle Explorer' } });
    await user.click(screen.getByRole('button', { name: 'Save Travel DNA' }));
    expect(await screen.findByText(/Saved Travel DNA "Gentle Explorer"/)).toBeTruthy();

    // Reset Travel DNA overrides removes custom profile overrides and recalculates without travel_dna
    request.mockResolvedValueOnce({ profile_id: 'prof-custom-1234', profile_version: 2 });
    request.mockResolvedValueOnce({ profiles: [] });
    request.mockResolvedValueOnce(demoPayload);
    await user.click(screen.getByRole('button', { name: 'Reset Travel DNA overrides' }));
    const lastDiscover = request.mock.calls.filter(([path]) => path === '/api/prism/discover').at(-1);
    expect(lastDiscover[1].body.travel_dna).toBeUndefined();
  });

  it('simulates multi-axis What-If scenarios, preserves baseline on discard, blocks stale apply, and commits valid apply', async () => {
    const user = userEvent.setup();
    render(<><PrismSearch /><PrismResults /></>);
    await screen.findByRole('heading', { name: '4 days in Bali' });

    const fourAdultPlan = makePlan('Balanced', 31800, 86.2, false);
    const whatIfResponse = {
      mode: 'hypothetical',
      mutated_baseline: false,
      scenario_fingerprint: 'whatif-abc123',
      status: 'FOUND',
      changed_dimensions: ['adults'],
      quote_context_invalidated: true,
      baseline_stale: false,
      can_apply: true,
      apply_blocked_reason: null,
      baseline: { label: 'Current baseline (unchanged)', preferences: basePreferences, plan: baselinePlan },
      baseline_carried_over: null,
      scenario: {
        label: 'Hypothetical scenario',
        preferences: { ...basePreferences, adults: 4 },
        plans: [fourAdultPlan],
        recommended: fourAdultPlan,
      },
      comparison: {
        has_target: true,
        metric_deltas: { accommodation: 12000, activities: 3600, transport: 0, total: 15600, travel_minutes: 0, fit_score: -2.3 },
        per_adult_total: { before: 8100, after: 7950, delta: -150 },
        occupancy: { adults_before: 2, adults_after: 4, nights_before: 3, nights_after: 3, rooms_before: 1, rooms_after: 2 },
        affected_decisions: { hotel_changed: false, supplier_changed: false, activities_added: [], activities_removed: [], locks_kept: [], locks_released: [] },
      },
      relaxations: [],
      diagnostics: ['Dates, duration, destination, or group size changed — prior quotes were invalidated.'],
    };

    // Open What-If modal & run 4-adult scenario
    await user.click(screen.getByRole('button', { name: 'What-If Simulator' }));
    const modal = await screen.findByRole('dialog', { name: 'What-If Simulator' });
    expect(within(modal).getByText(/Hypothetical Sandbox · Baseline Preserved/)).toBeTruthy();

    request.mockResolvedValueOnce(whatIfResponse);
    await user.click(within(modal).getByRole('button', { name: '4 adults (occupancy check)' }));

    expect(await within(modal).findByText(/Quotes re-evaluated for new context/)).toBeTruthy();
    expect(within(modal).getByText(/2 adults \(1 rm\) → 4 adults \(2 rm\)/)).toBeTruthy();
    expect(within(modal).getByRole('table', { name: 'Baseline (preserved) vs Hypothetical scenario' })).toBeTruthy();

    // Discard leaves baseline 100% untouched (AC-23.01)
    await user.click(within(modal).getByRole('button', { name: 'Discard scenario' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByText('2 adults')).toBeTruthy();
    expect(within(screen.getByRole('complementary', { name: 'Price and preference fit' })).getByText('₹16,200')).toBeTruthy();

    // Stale baseline revision disables Apply scenario (AC-23.03)
    await user.click(screen.getByRole('button', { name: 'What-If Simulator' }));
    const modal2 = await screen.findByRole('dialog', { name: 'What-If Simulator' });
    request.mockResolvedValueOnce({
      ...whatIfResponse,
      baseline_stale: true,
      can_apply: false,
      apply_blocked_reason: 'Saved itinerary was updated to revision #2. Refresh your baseline before applying.',
    });
    await user.click(within(modal2).getByRole('button', { name: 'Run What-If simulation' }));
    expect(await within(modal2).findByText(/Baseline revision is stale/)).toBeTruthy();
    expect(within(modal2).getByRole('button', { name: 'Apply scenario' }).disabled).toBe(true);

    // Fresh feasible simulation -> explicit Apply commits scenario cleanly
    request.mockResolvedValueOnce(whatIfResponse);
    await user.click(within(modal2).getByRole('button', { name: '4 adults (occupancy check)' }));
    const applyBtn = within(modal2).getByRole('button', { name: 'Apply scenario' });
    expect(applyBtn.disabled).toBe(false);

    request.mockResolvedValueOnce({
      applied: true,
      quote_revalidated: true,
      preferences: { ...basePreferences, adults: 4 },
      plan: fourAdultPlan,
      discovery: { ...demoPayload, preferences: { ...basePreferences, adults: 4 }, plans: [fourAdultPlan], recommended: fourAdultPlan },
      saved_itinerary: null,
    });
    await user.click(applyBtn);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(await screen.findByText(/What-If scenario applied after live quote revalidation/)).toBeTruthy();
    expect(screen.getByText('4 adults')).toBeTruthy();
  });
});
