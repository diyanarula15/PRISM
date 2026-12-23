import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { PrismResults, PrismSearch } from './PrismDemo.jsx';
import { OperatorWorkspace } from './OperatorConsole.jsx';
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
  interests: ['nature', 'culture'],
  pace: 'balanced',
  flexible_cancellation: true,
  min_quality: 3,
};

const hotelOffer = {
  id: 'h-sanctuary-1',
  canonical_id: 'hotel-sanctuary-ubud',
  room_group_id: 'rg-king-1',
  name: 'Sanctuary Ubud Villa',
  canonical_name: 'Sanctuary Ubud Villa',
  supplier: 'Orbit Sample',
  destination: 'Bali',
  base_price: 4200,
  taxes: 400,
  mandatory_fees: 0,
  total_price: 4600,
  currency: 'INR',
  refundable: null,
  available: true,
  quality: 4.6,
  room: { name: 'Deluxe King', occupancy: 2 },
  eligible: true,
  score: 86.5,
  is_recommended: true,
  is_lowest_price: true,
  explanations: ['Scores 35/35 on all-in price within this group.'],
  ranking_explanation: {
    explanation_kind: 'ranking',
    explanation_version: 'prism-explain-v1',
    ranking_version: 'prism-rank-v2',
    match_algorithm_version: 'prism-match-v3',
    explanation_fingerprint: 'rankfp1234567890',
    compact_summary: 'Recommended & lowest all-in price (₹13,800); rank 86.5/100.',
    reason_codes: ['OFFER_RECOMMENDED_TOP_RANK', 'OFFER_LOWEST_ALL_IN_PRICE', 'MISSING_REFUNDABILITY_NEUTRAL'],
    missing_evidence: [{ field: 'refundable', status: 'unknown', reason: 'Refundability not disclosed by supplier.' }],
    audit_metadata: {
      offer_id: 'h-sanctuary-1',
      ranking_version: 'prism-rank-v2',
      explanation_fingerprint: 'rankfp1234567890',
    },
  },
};

const expOffer = {
  id: 'e-walk-1',
  canonical_id: 'exp-walk',
  name: 'Morning Terrace Walk',
  display_name: 'Morning Terrace Walk',
  supplier: 'Kaleido',
  total_price: 1500,
  currency: 'INR',
  refundable: true,
  available: true,
  quality: 4.5,
  transfers: true,
  interests: ['nature'],
  eligible: true,
  score: 88.0,
};

const planA = {
  id: 'prism-plan-a',
  label: 'Balanced',
  hotel: hotelOffer,
  experiences: [expOffer],
  selection: { hotel_offer_id: hotelOffer.id, experience_offer_ids: [expOffer.id], locked_offer_ids: [] },
  schedule: [{
    day: 1,
    date: '2027-04-10',
    events: [{ offer_id: expOffer.id, name: expOffer.name, start_minute: 540, end_minute: 660, travel_minutes: 30, transport_cost: 0 }],
  }],
  feasible: true,
  violations: [],
  metrics: { accommodation: 13800, activities: 3000, transport: 0, total: 16800, travel_minutes: 30, fit_score: 89.2 },
  score_breakdown: { interests: 25, quality: 18, budget: 14, pace: 14, cancellation: 9, reliability: 9.2 },
  explanations: ['Balanced preference fit and cost.'],
  explanation_bundle: {
    explanation_kind: 'optimization',
    explanation_version: 'prism-explain-v1',
    ranking_version: 'prism-rank-v2',
    match_algorithm_version: 'prism-match-v3',
    catalogue_revision: 12,
    plan_fingerprint: 'prism-plan-a',
    explanation_fingerprint: 'planfp9876543210',
    compact_reason: 'Balanced: ₹16,800 total · 89.2/100 fit (vs Budget Optimized: ₹600 more, +4.2 fit pts.)',
    pricing_reconciliation: {
      reconciled: true,
      formula: '₹13,800 stay + ₹3,000 activities + ₹0 transport = ₹16,800',
    },
    hard_constraint_outcomes: [
      { code: 'BUDGET_CAP', label: 'Within ₹65,000 budget', status: 'passed', detail: '₹48,200 under budget.' },
      { code: 'ROOM_OCCUPANCY', label: 'Confirmed room occupancy (2 adults)', status: 'passed', detail: '1 room allocated.' },
    ],
    tradeoff_vs_alternatives: [
      { compared_plan_id: 'prism-plan-b', compared_label: 'Budget Optimized', summary: 'vs Budget Optimized: ₹600 more, +4.2 fit pts.' },
    ],
    missing_or_weak_evidence: [
      { field: 'hotel_refundability', status: 'unknown', detail: 'Sanctuary Ubud Villa refundability is not confirmed by supplier.' },
    ],
    audit_trace: {
      plan_id: 'prism-plan-a',
      hotel_offer_id: 'h-sanctuary-1',
      ranking_version: 'prism-rank-v2',
      match_algorithm_version: 'prism-match-v3',
      explanation_fingerprint: 'planfp9876543210',
      catalogue_revision: 12,
    },
  },
};

const demoPayload = {
  demo: true,
  disclaimer: 'Sample Bali package.',
  preferences: basePreferences,
  available_destinations: ['Bali'],
  supported_date_range: { min_date: '2027-04-01', max_date: '2027-04-30', reference_date: '2027-04-01' },
  status: 'FOUND',
  search_complete: true,
  optimality_scope: 'exact',
  hotel_groups: [{
    id: 'hotel-sanctuary-ubud',
    name: 'Sanctuary Ubud Villa',
    confidence: 0.97,
    algorithm_version: 'prism-match-v3',
    matching_explanation_kind: 'matching',
    match_algorithm_version: 'prism-match-v3',
    ranking_version: 'prism-rank-v2',
    reason_codes: ['NAME_STRONG_MATCH', 'GEO_PROXIMITY_STRONG'],
    evidence: ['Name, address and coordinates agree.'],
    offers: [hotelOffer],
  }],
  experience_groups: [{ id: 'exp-walk', name: 'Morning Terrace Walk', confidence: 0.98, evidence: [], offers: [expOffer] }],
  plans: [planA],
  recommended: planA,
  diagnostics: [],
};

const operatorOverviewPayload = {
  catalogue_revision: 12,
  authorization: { mode: 'demo_local', documentation: 'Local demo operator mode.' },
  counts: { pending_reviews: 2, uncertain_hotels: 1, uncertain_rooms: 1, uncertain_experiences: 0, quarantined_records: 0, resolved_reviews: 4, locked_mappings: 2 },
  data_quality: { missing_coordinates: 0, missing_address: 0, missing_room_attributes: 0, incomplete_experience_inclusions: 0 },
  recent_quarantine: [],
};

const labOverviewPayload = {
  lab_version: 'prism-lab-v1',
  environment: { python: '3.14.0', sqlite: '3.50.4', platform: 'macOS', machine: 'arm64', dataset_profile: 'full', catalogue_revision: 12 },
  datasets: {
    matching_examples_total: 4187,
    matching_examples_by_type: { hotel: 1800, room: 1200, experience: 1187 },
    matching_examples_by_split: { train: 2500, validation: 800, test: 887 },
    adversarial_suite_pairs: 252,
    adversarial_suite_clusters: 8,
    ranking_cases_total: 24,
    ranking_cases_by_split: { train: 14, validation: 5, test: 5 },
  },
  latest_runs: {
    matching_adversarial: {
      eval_run_id: 'eval-madv-1',
      suite_type: 'matching_adversarial',
      status: 'passed',
      metrics: {
        by_type: {
          hotel: { precision: 1.0, recall: 0.87, f1: 0.93, fp: 0, fn: 4, total: 96 },
          room: { precision: 1.0, recall: 0.9, f1: 0.9474, fp: 0, fn: 3, total: 72 },
          experience: { macro_f1: 0.9599, accuracy: 0.96, false_equivalent_merges: 0, total: 84 },
        },
      },
    },
    matching_synthetic: null,
    ranking: {
      eval_run_id: 'eval-rank-1',
      suite_type: 'ranking',
      status: 'passed',
      metrics: {
        cases_evaluated: 24,
        prism_ranker: { algorithm_version: 'prism-rank-v2', ndcg_at_3: 0.9421, ndcg_at_5: 0.951, mrr: 0.9167 },
        price_first_baseline: { algorithm_version: 'price-first-baseline-v1', ndcg_at_3: 0.781, ndcg_at_5: 0.812, mrr: 0.75 },
        delta_vs_baseline: { wins: 16, ties: 6, losses: 2 },
      },
    },
    optimizer: {
      eval_run_id: 'eval-opt-1',
      suite_type: 'optimizer',
      status: 'passed',
      metrics: {
        feasibility_rate: 1.0,
        oracle_agreement: { agreement_rate: 1.0 },
        schedule_memo_stats: { hit_rate: 0.64 },
        latencies: {
          discover_and_optimize: { p50_ms: 42.5, p95_ms: 78.1 },
          trust_radar_single_query: { p50_ms: 2.1 },
        },
        environment: { platform: 'macOS', machine: 'arm64' },
        note: 'Local wall-clock measurements only.',
      },
    },
  },
  failed_runs_count: 1,
  recent_runs: [
    {
      eval_run_id: 'eval-fail-99',
      suite_type: 'matching_synthetic',
      status: 'failed',
      error: 'Simulated benchmark failure remains visible',
      algorithm_version: 'prism-match-v3',
      dataset_version: 'fixture@rev-12',
      runtime_ms: 0.4,
      executed_at: '2027-04-01T10:00:00+00:00',
    },
  ],
  comparable_price_competitiveness: {
    comparable_context_definition: '(canonical_property_id, room_group_id, refundable_status, meal_plan) with >= 2 suppliers',
    comparable_bucket_count: 42,
    avg_cross_supplier_spread_pct: 11.4,
    by_supplier: [{ supplier: 'Orbit Sample', comparable_contexts: 30, cheapest_win_rate: 0.6, avg_gap_above_lowest_inr: 210, avg_gap_above_lowest_pct: 3.1 }],
  },
  supplier_trust_radar: [
    { supplier_id: 'sup-orbit', supplier_name: 'Orbit Sample', trust_score: 0.91, trust_lower_bound: 0.885, observation_count: 1200, quote_accuracy: 0.95, availability_accuracy: 0.94 },
  ],
  operational_and_pilot: {
    sample_consolidation: { offers_consolidated: 2212, denominator: 2375, consolidation_ratio: 0.9314 },
    revalidation_live_ledger: { recheck_failure_rate: null, recheck_failure_numerator: 0, denominator: 0, note: 'No rechecks yet.' },
    operational_event_ledger_synthetic: { price_drift_rate: 0.042, price_drift_numerator: 120, price_drift_denominator: 2850 },
    pilot_only_metrics: {
      search_to_book_conversion: { value: null, status: 'requires_authorized_pilot', note: 'Requires controlled live pilot traffic.' },
      time_to_decision_seconds: { value: null, status: 'requires_authorized_pilot', note: 'Requires live session telemetry.' },
    },
  },
  documented_formulas: { ndcg_at_k: 'DCG@k / IDCG@k' },
};

describe('PRISM Feature #17 (Typed Explanations) & Feature #18 (Supplier Intelligence Lab)', () => {
  afterEach(() => {
    stopPrismRequests();
    cleanup();
  });

  beforeEach(() => {
    vi.resetAllMocks();
    prismStore.setState({ form: basePreferences, savedItinerary: null, notice: '', impactSummary: '' });
  });

  it('renders reconciled Feature #17 explanations, separates match vs ranking, and discloses missing evidence & audit trace', async () => {
    request.mockImplementation((path) => {
      if (path === '/api/prism/demo') return Promise.resolve(demoPayload);
      if (path === '/api/prism/traveler-profiles') return Promise.resolve({ profiles: [] });
      return Promise.reject(new Error(`Unexpected request ${path}`));
    });

    const user = userEvent.setup();
    render(<><PrismSearch /><PrismResults /></>);
    await screen.findByRole('heading', { name: '4 days in Bali' });

    // Cards show no reasoning. The trade-off summary stays inside the details.
    expect(screen.getAllByText(/vs Budget Optimized: ₹600 more, \+4\.2 fit pts/).every((node) => node.closest('details'))).toBe(true);

    // Expand "Why this plan fits" disclosure (AC-17.01, AC-17.02, FR-17.04)
    await user.click(screen.getByText('Why this plan fits'));
    expect(screen.getByText(/₹13,800 stay \+ ₹3,000 activities \+ ₹0 transport = ₹16,800/)).toBeTruthy();
    expect(screen.getByText(/Pass: Within ₹65,000 budget/)).toBeTruthy();
    expect(screen.getByText(/Weak or missing evidence \(not fabricated\)/)).toBeTruthy();
    await user.click(screen.getByText('Inspection & version trace'));
    expect(screen.getByText('planfp9876543210')).toBeTruthy();

    // Open Supplier X-Ray and verify Matching vs Ranking separation (FR-17.01)
    await user.click(within(document.querySelector('.prism-stay')).getByRole('button', { name: /^Swap & preview ripple:/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Supplier X-Ray' });
    expect(within(dialog).getByText(/Matching evidence \(entity match · prism-match-v3\)/)).toBeTruthy();
    expect(within(dialog).getByText(/Recommended & lowest all-in price \(₹13,800\); rank 86\.5\/100\./)).toBeTruthy();
    expect(within(dialog).getByText(/Unknown \/ weak evidence: Refundable \(unknown\)/)).toBeTruthy();
    expect(within(dialog).getByText('rankfp1234567890')).toBeTruthy();
  });

  it('loads lazy Feature #18 Supplier Intelligence Lab tab, displays failed runs & pilot boundaries, and triggers suite runs', async () => {
    request.mockImplementation((path, options) => {
      if (path === '/api/prism/operator/overview') return Promise.resolve(operatorOverviewPayload);
      if (path === '/api/prism/match-review') return Promise.resolve({ items: [], total: 0, available_filters: {} });
      if (path === '/api/prism/lab/overview') return Promise.resolve(labOverviewPayload);
      if (path === '/api/prism/lab/runs' && options?.method === 'POST') {
        return Promise.resolve({ suite: 'ranking', results: { ranking: { status: 'passed' } } });
      }
      return Promise.reject(new Error(`Unexpected request ${path}`));
    });

    const user = userEvent.setup();
    render(<OperatorWorkspace />);
    await screen.findByRole('tab', { name: 'Intelligence Lab' });

    // Lab API is NOT called until operator opens the Intelligence Lab tab (Playbook §24 lazy loading)
    expect(request.mock.calls.some(([p]) => p === '/api/prism/lab/overview')).toBe(false);

    await user.click(screen.getByRole('tab', { name: 'Intelligence Lab' }));
    expect(await screen.findByRole('heading', { name: 'Supplier Intelligence Lab' })).toBeTruthy();

    // FR-18.01: Rooms distinguished from Hotels & Experiences
    expect(screen.getByText('Rooms (distinguished)')).toBeTruthy();
    // FR-18.02 & AC-18.03: NDCG@k vs Price-First Baseline on identical cases
    expect(screen.getByText(/24 identical labeled cases/)).toBeTruthy();
    expect(screen.getByText('0.9421')).toBeTruthy();
    expect(screen.getByText('0.7810')).toBeTruthy();
    // FR-18.03: Exact oracle agreement & latency
    expect(screen.getByText('42.5 ms / 78.1 ms')).toBeTruthy();
    // FR-18.04: Pilot-only metrics strictly guarded
    expect(screen.getAllByText('Requires authorized pilot').length).toBeGreaterThanOrEqual(2);
    // AC-18.02: Failed run stays visible
    expect(screen.getByText('Simulated benchmark failure remains visible')).toBeTruthy();

    // Trigger a live benchmark suite execution
    await user.click(screen.getByRole('button', { name: 'Ranking NDCG@k' }));
    expect(await screen.findByText(/Executed and persisted "Ranking NDCG@k vs Baseline"/)).toBeTruthy();
  });
});
