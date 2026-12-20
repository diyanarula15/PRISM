import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import TravelDnaPanel from './TravelDnaPanel.jsx';
import StayGravityMap from './StayGravityMap.jsx';
import SupplierConnectivityPanel from './SupplierConnectivityPanel.jsx';
import { OperatorWorkspace } from './OperatorConsole.jsx';
import { prismStore, stopPrismRequests } from './prismState.js';

vi.mock('../../services/apiClient.js', () => ({
  request: vi.fn(),
}));

import { request } from '../../services/apiClient.js';

const operatorOverview = {
  catalogue_revision: 15,
  authorization: { mode: 'demo_local', documentation: 'Local operator mode.' },
  counts: { pending_reviews: 0, uncertain_hotels: 0, uncertain_rooms: 0, uncertain_experiences: 0, quarantined_records: 0, resolved_reviews: 2, locked_mappings: 1 },
  data_quality: { missing_coordinates: 0, missing_address: 0, missing_room_attributes: 0, incomplete_experience_inclusions: 0 },
  recent_quarantine: [],
};

const labOverview = {
  lab_version: 'prism-lab-v1',
  environment: { python: '3.14.0', sqlite: '3.50.4', platform: 'macOS', machine: 'arm64', dataset_profile: 'full', catalogue_revision: 15 },
  datasets: { matching_examples_total: 4187, adversarial_suite_pairs: 252, adversarial_suite_clusters: 8, ranking_cases_total: 24 },
  latest_runs: {
    ml_ranking: {
      eval_run_id: 'eval-ml-1',
      suite_type: 'ml_ranking',
      status: 'passed',
      metrics: {
        train_cases: 14,
        held_out_cases: 10,
        invalid_offers_rescued: 0,
        rollout_recommendation: 'Eligible for ml_shadow observation behind feature flag.',
        held_out_comparison: {
          ml_ranker: { algorithm_version: 'prism-ltr-pairwise-v1', ndcg_at_3: 0.95, ndcg_at_5: 0.96, mrr: 0.93 },
          deterministic_baseline: { algorithm_version: 'prism-rank-v2', ndcg_at_3: 0.94, ndcg_at_5: 0.95, mrr: 0.91 },
          price_first_baseline: { algorithm_version: 'price-first-baseline-v1', ndcg_at_3: 0.78, ndcg_at_5: 0.81, mrr: 0.74 },
        },
      },
    },
    reoptimization: {
      eval_run_id: 'eval-reopt-1',
      suite_type: 'reoptimization',
      status: 'passed',
      metrics: {
        equivalence_rate: 1.0,
        full_solve_p50_ms: 84.0,
        incremental_reuse_p50_ms: 42.0,
        exact_replay_p50_ms: 0.9,
        speedup_replay_x: 93.3,
      },
    },
  },
  ml_ranking_state: { ranking_mode: 'deterministic', model_loaded: true, model: { model_version: 'prism-ltr-pairwise-v1', artifact_fingerprint: 'mlfp1234', train_pairs: 120 } },
  reoptimization_cache_stats: { discovery_hits: 4, schedule_hits: 32, route_hits: 18 },
  failed_runs_count: 0,
  recent_runs: [],
  supplier_trust_radar: [],
  operational_and_pilot: null,
  documented_formulas: {},
};

const kgPaths = {
  kg_version: 'prism-kg-relational-v2',
  catalogue_revision: 15,
  total_matches: 1,
  candidates: [{
    canonical_id: 'hotel-ubud-1',
    canonical_name: 'Ubud Lotus Retreat',
    property_type: 'boutique',
    quality_rating: 4.7,
    matching_offer_count: 2,
    suppliers: ['Orbit Sample', 'Maple Sample'],
    min_sample_price_inr: 4800,
    nearby_attraction_count: 3,
    relationship_paths: ['Orbit Sample -[OFFERS]-> Ubud Lotus Retreat (2 refundable offer(s))', 'Ubud Lotus Retreat -[NEAR (~15 min)]-> Campuhan Ridge Walk'],
  }],
  graph_path_does_not_imply_live_availability: true,
  disclaimer: 'Graph paths explain canonical proximity and policy attributes only.',
};

const kgNeighborhood = {
  kg_version: 'prism-kg-relational-v2',
  catalogue_revision: 15,
  center: { type: 'hotel', id: 'hotel-ubud-1', label: 'Ubud Lotus Retreat' },
  node_count: 2,
  edge_count: 1,
  nodes: [
    { id: 'hotel-ubud-1', type: 'hotel', label: 'Ubud Lotus Retreat', is_center: true },
    { id: 'sup-orbit', type: 'supplier', label: 'Orbit Sample', is_center: false },
  ],
  edges: [
    { source_entity_type: 'supplier', source_entity_id: 'sup-orbit', relationship_type: 'OFFERS', target_entity_type: 'hotel', target_entity_id: 'hotel-ubud-1', provenance: 'prism_supplier_hotel_mappings', confidence: 0.99 },
  ],
};

const connectorsPayload = {
  connectivity_version: 'prism-connectivity-v1',
  demo_has_no_live_side_effects: true,
  connectors: [
    {
      connector_id: 'sandbox-hotel-partner',
      supplier_name: 'Sandbox Hotel Partner',
      kind: 'hotel',
      adapter_name: 'canonical',
      mode: 'sandbox_contract',
      capabilities: { fetch_inventory: true, pagination: true, availability_recheck: true, booking_handoff: false },
      credentials_configured: true,
      required_env_var_names: [],
      rate_limiter: { capacity: 8, tokens_available: 8 },
      circuit_breaker: { state: 'closed', consecutive_failures: 0, failure_threshold: 2 },
      freshness_state: 'never_synced',
      last_verified_at: null,
    },
    {
      connector_id: 'authorized-live-hotel-partner',
      supplier_name: 'Authorized Live Hotel API (Partner Slot)',
      kind: 'hotel',
      adapter_name: 'atlas_nested',
      mode: 'authorized_live',
      capabilities: { fetch_inventory: true, pagination: true },
      credentials_configured: false,
      required_env_var_names: ['PRISM_ENABLE_LIVE_CONNECTORS', 'PRISM_LIVE_HOTEL_API_KEY'],
      rate_limiter: { capacity: 20, tokens_available: 20 },
      circuit_breaker: { state: 'closed', consecutive_failures: 0, failure_threshold: 3 },
      freshness_state: 'unconfigured_live',
      last_verified_at: null,
    },
  ],
};

describe('PRISM Features #24 (ML Ranking), #25 (Consent Learning), #26 (Connectivity), #28 (Reoptimization), #29 (Knowledge Graph)', () => {
  afterEach(() => {
    stopPrismRequests();
    cleanup();
  });

  beforeEach(() => {
    vi.resetAllMocks();
  });

  it('supports opt-in Feature #25 consent toggle, feedback signal, explicit-override priority, and opt-out purge', async () => {
    prismStore.setState({
      form: { destination: 'Bali', start_date: '2027-04-10', days: 4, adults: 2, budget: 65000, interests: ['culture', 'nature'], pace: 'balanced', flexible_cancellation: true, min_quality: 3 },
      travelDna: { profile_id: 'prof-test-1', hard_constraints: {}, interest_weights: { nature: 0.9 }, provenance: { 'interest:nature': 'explicit' } },
      dnaStatus: { status: 'idle', message: '', error: '' },
    });

    request.mockImplementation((path, options) => {
      if (path === '/api/prism/traveler-profiles/prof-test-1/suggestions') {
        return Promise.resolve({ learning_consent: false, retention_policy: 'session_only', active: false, notice: 'Preference learning is opted out.' });
      }
      if (path === '/api/prism/traveler-profiles/prof-test-1/consent' && options?.method === 'POST') {
        const consent = Boolean(options.body?.learning_consent);
        return Promise.resolve({
          profile: { learning_consent: consent, retention_policy: consent ? 'profile_retained' : 'session_only' },
          purged_signals: consent ? 0 : 1,
          suggestions: {
            learning_consent: consent,
            active: consent,
            suggested_interest_weights: {},
            blocked_by_explicit_overrides: [],
            notice: consent ? 'Consent active.' : 'Opted out.',
          },
        });
      }
      if (path === '/api/prism/traveler-profiles/prof-test-1/feedback' && options?.method === 'POST') {
        return Promise.resolve({
          recorded: true,
          suggestions: {
            learning_consent: true,
            active: true,
            suggested_interest_weights: {
              culture: { suggested_weight: 0.72, why_inferred: 'Inferred from 1 consented signal(s).' },
            },
            blocked_by_explicit_overrides: [{ field: 'interest:nature' }],
            notice: 'Derived 1 soft suggestion.',
          },
        });
      }
      return Promise.reject(new Error(`Unexpected request ${path}`));
    });

    const user = userEvent.setup();
    render(<TravelDnaPanel />);
    await user.click(screen.getByText(/Customize Travel DNA/));
    const consentBox = await screen.findByLabelText(/Allow opt-in preference learning/i);
    await user.click(consentBox);
    expect(await screen.findByText(/Opt-in preference learning enabled/)).toBeTruthy();

    await user.click(screen.getByRole('button', { name: 'Like current interests' }));
    expect(await screen.findByText(/Suggested Culture \(72%\)/)).toBeTruthy();
    expect(screen.getByText(/Explicit override priority active: interest:nature/)).toBeTruthy();

    await user.click(screen.getByRole('button', { name: /Opt out & clear learned data/ }));
    expect(await screen.findByText(/1 learned signal\(s\) cleared/)).toBeTruthy();
  });

  it('renders #24 ML rollout, #28 Reoptimization stats, #29 Knowledge Graph explorer, and #26 Connectors panel in Operator Console', async () => {
    request.mockImplementation((path, options) => {
      if (path === '/api/prism/operator/overview') return Promise.resolve(operatorOverview);
      if (path === '/api/prism/match-review') return Promise.resolve({ items: [], total: 0, available_filters: {} });
      if (path === '/api/prism/lab/overview') return Promise.resolve(labOverview);
      if (path === '/api/prism/lab/ml-ranking/mode' && options?.method === 'POST') {
        return Promise.resolve({ ranking_mode: options.body.ranking_mode });
      }
      if (path === '/api/prism/knowledge-graph/paths') return Promise.resolve(kgPaths);
      if (path === '/api/prism/knowledge-graph/neighborhood') return Promise.resolve(kgNeighborhood);
      if (path === '/api/prism/suppliers/trust') {
        return Promise.resolve({
          destination: null,
          suppliers: [
            {
              supplier_id: 'sup-atlas',
              supplier_code: 'atlas_hotels',
              supplier_name: 'Atlas Direct Stays',
              observation_count: 140,
              trust_score: 0.91,
              trust_lower_bound: 0.85,
              confidence: 0.74,
              quote_accuracy: 0.94,
              availability_accuracy: 0.96,
              timeout_rate: 0.09,
              error_rate: 0.02,
              policy_discrepancy_rate: 0.01,
              is_synthetic: true,
              data_source_label: 'Simulated reliability history',
              window_start: '2027-04-01T00:00:00Z',
              window_end: '2027-04-03T00:00:00Z',
              error_attribution: { timeouts: 6, search_failures: 1, malformed_responses: 0, price_drifts: 3, availability_mismatches: 2, policy_discrepancies: 1, revalidation_checks: 4 },
              anomaly_flags: [{ code: 'ELEVATED_TIMEOUT_RATE', severity: 'warning', label: 'Timeout rate 9.0% exceeds 8% threshold' }],
            },
          ],
        });
      }
      if (path === '/api/prism/suppliers/trust/sup-atlas/events') {
        return Promise.resolve({
          supplier_id: 'sup-atlas',
          supplier_name: 'Atlas Direct Stays',
          data_source_label: 'Simulated reliability history',
          raw_event_count: 12,
          deduplicated_event_count: 10,
          duplicate_retry_count: 2,
          events: [
            { id: 1, event_type: 'timeout', destination: 'Bali', offer_id: 'h-bali-1', latency_ms: 4100, status_code: '504', price_delta_inr: null, occurred_at: '2027-04-02T10:00:00Z' },
          ],
          revalidation_events: [],
          no_pii_stored: true,
        });
      }
      if (path === '/api/prism/connectors') return Promise.resolve(connectorsPayload);
      if (path === '/api/prism/connectors/tbo-staging-api/replay-cache') return Promise.resolve({ connector_id: 'tbo-staging-api', count: 0, items: [] });
      if (path === '/api/prism/quarantine') return Promise.resolve({ total: 0, status_counts: {}, items: [] });
      if (path === '/api/prism/connectors/sandbox-hotel-partner/sync' && options?.method === 'POST') {
        return Promise.resolve({
          connector_id: 'sandbox-hotel-partner',
          status: 'ok',
          freshness_state: 'verified_sandbox',
          pages_fetched: 2,
          records_fetched: 2,
          ingestion: { run_id: 'run-sbx-1', catalogue_revision: 16 },
        });
      }
      return Promise.reject(new Error(`Unexpected request ${path}`));
    });

    const user = userEvent.setup();
    render(<OperatorWorkspace />);

    // Feature #24 & #28 inside Intelligence Lab tab
    await user.click(await screen.findByRole('tab', { name: 'Intelligence Lab' }));
    expect(await screen.findByText(/Advanced ML ranking \(#24\)/)).toBeTruthy();
    expect(screen.getByText(/0.9 ms \(93\.3×\)/)).toBeTruthy();
    await user.selectOptions(screen.getByLabelText(/ML ranking rollout flag/i), 'ml_shadow');
    expect(await screen.findByText(/ML ranking rollout flag set to "ml_shadow"/)).toBeTruthy();

    // Feature #29 Knowledge Graph tab
    await user.click(screen.getByRole('tab', { name: 'Knowledge Graph' }));
    expect((await screen.findAllByText('Ubud Lotus Retreat')).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/Graph paths explain canonical proximity/)).toBeTruthy();
    expect(screen.getByRole('img', { name: /Focused knowledge graph neighborhood for Ubud Lotus Retreat/ })).toBeTruthy();

    // Feature #15 Dedicated Supplier Trust Radar tab & retry-deduplicated event drill-down
    await user.click(screen.getByRole('tab', { name: 'Trust Radar' }));
    expect(await screen.findByText('Atlas Direct Stays')).toBeTruthy();
    expect(screen.getByText(/Timeout rate 9\.0% exceeds 8% threshold/)).toBeTruthy();
    await user.click(screen.getByRole('button', { name: 'Inspect events' }));
    expect(await screen.findByText(/Duplicate retries collapsed: 2/)).toBeTruthy();
    expect(screen.getByText('timeout')).toBeTruthy();

    // Feature #26 Multi-Supplier Connectivity tab
    await user.click(screen.getByRole('tab', { name: 'Connectors' }));
    expect(await screen.findByText('Sandbox Hotel Partner')).toBeTruthy();
    expect(screen.getByText('Authorized live (unconfigured)')).toBeTruthy();
    await user.click(screen.getAllByRole('button', { name: 'Sync now' })[0]);
    expect((await screen.findAllByText(/verified_sandbox/)).length).toBeGreaterThanOrEqual(1);
  });

  it('renders #13 Stay Gravity zones and #20 interactive daily route legs with explicit unknown-route honesty', async () => {
    const gravity = {
      hotel_pin: { lat: -8.5069, lng: 115.2625, name: 'Ubud Lotus Retreat' },
      easy_count: 1,
      moderate_count: 0,
      distant_count: 0,
      unknown_count: 1,
      timezone: 'Asia/Makassar',
      unknown_route_warning: '1 planned activity lacks verified route coordinates and is shown as unknown (never 0 min).',
      estimation_disclaimer: 'Commute times combine stored destination route estimates with road-adjusted coordinate estimates.',
      activity_reachability: [
        {
          offer_id: 'e-ubud-1',
          name: 'Sacred Monkey Forest Walk',
          day: 1,
          start_minute: 540,
          end_minute: 660,
          lat: -8.5194,
          lng: 115.2587,
          one_way_minutes: 12,
          distance_km: 1.8,
          transfers_included: true,
          accessibility_band: 'easy',
          route_source: 'stored_route_matrix',
          is_missing_route: false,
        },
        {
          offer_id: 'e-unknown-2',
          name: 'Unmapped Hidden Waterfall',
          day: 2,
          start_minute: 600,
          end_minute: 720,
          lat: null,
          lng: null,
          one_way_minutes: null,
          distance_km: null,
          transfers_included: false,
          accessibility_band: 'unknown',
          route_source: 'unknown',
          is_missing_route: true,
        },
      ],
      daily_legs: [
        {
          day: 1,
          date: '2027-04-10',
          leg_index: 1,
          leg_kind: 'hotel_to_activity',
          from_label: 'Ubud Lotus Retreat',
          to_label: 'Sacred Monkey Forest Walk',
          duration_minutes: 12,
          estimated_cost_inr: 0,
          included_in_offer: true,
          is_missing_route: false,
        },
      ],
    };

    const user = userEvent.setup();
    render(<StayGravityMap gravity={gravity} planLabel="Ubud Lotus Retreat" />);
    expect(screen.getByRole('img', { name: /Stay Gravity accessibility and route map for Ubud Lotus Retreat/ })).toBeTruthy();
    expect(screen.getByText(/Local TZ: Asia\/Makassar/)).toBeTruthy();
    expect(screen.getByText(/Route unknown \(coordinates missing — not 0 min\)/)).toBeTruthy();

    await user.click(screen.getByRole('button', { name: 'Day 1' }));
    expect(screen.getByText('Sacred Monkey Forest Walk')).toBeTruthy();
    expect(screen.queryByText('Unmapped Hidden Waterfall')).toBeNull();
  });

  it('requests TBO directories explicitly and carries the selected city into hotel search', async () => {
    const syncs = [];
    const connector = {
      connector_id: 'tbo-staging-api', mode: 'tbo_staging',
      quota: { calls_limit: 100, calls_used: 0, replay_cache_compressed_bytes: 0 },
    };
    request.mockImplementation(async (path, options) => {
      if (path === '/api/prism/connectors') return { connectors: [connector] };
      if (path.endsWith('/sync')) {
        const { mode, endpoint } = options.body;
        syncs.push(options.body);
        const live = mode === 'live_refresh';
        return {
          connector_id: connector.connector_id, endpoint, status: 'ok',
          cache_hit: !live, source: live ? 'live_tbo_staging' : 'replay_cache',
          live_api_calls_used: live ? 1 : 0,
          cities: endpoint === 'city_list' ? [{ code: '115936', name: 'Dubai' }] : undefined,
        };
      }
      return { items: [] };
    });
    const user = userEvent.setup();
    render(<SupplierConnectivityPanel />);
    const endpoint = await screen.findByLabelText('TBO Staging endpoint');
    const mode = screen.getByLabelText('TBO Staging sync mode');
    const run = () => screen.getByRole('button', { name: /Run TBO/ });
    await user.selectOptions(endpoint, 'hotel_static');
    await user.click(run());
    await user.selectOptions(mode, 'cache_first');
    expect(run().disabled).toBe(true);
    await user.selectOptions(endpoint, 'city_list');
    await user.type(screen.getByLabelText('Country code'), 'ae');
    await user.click(run());
    expect(await screen.findByText(/Cache hit/)).toBeTruthy();
    await user.selectOptions(screen.getByLabelText('Choose a city'), '115936');
    await user.selectOptions(endpoint, 'hotel_static');
    expect(screen.getByLabelText('City code').value).toBe('115936');
    await user.click(run());
    await user.selectOptions(mode, 'live_refresh');
    await user.click(run());
    expect(await screen.findByText(/Live response/)).toBeTruthy();
    await user.selectOptions(endpoint, 'hotel_search');
    expect(screen.getByLabelText('City code').value).toBe('115936');
    await user.selectOptions(endpoint, 'city_list');
    await user.clear(screen.getByLabelText('Country code'));
    expect(screen.queryByLabelText('Choose a city')).toBeNull();
    await user.selectOptions(endpoint, 'hotel_static');
    expect(screen.getByLabelText('City code').value).toBe('');
    const params = { CityCode: '115936', IsDetailedResponse: 'true' };
    expect(syncs).toEqual([
      { mode: 'replay_only', endpoint: 'hotel_static' },
      { mode: 'cache_first', endpoint: 'city_list', search_params: { CountryCode: 'AE' } },
      { mode: 'cache_first', endpoint: 'hotel_static', search_params: params },
      { mode: 'live_refresh', endpoint: 'hotel_static', search_params: params },
    ]);
  });

  it('renders TBO Staging Quota Meter, SQLite Replay Cache, 70-Supplier Stress Sync & Dead-Letter Quarantine triage', async () => {
    const tboConnectors = {
      connectivity_version: 'prism-connectivity-v2',
      demo_has_no_live_side_effects: true,
      connectors: [
        {
          connector_id: 'tbo-staging-api',
          supplier_name: 'TBO Staging Multi-Supplier API',
          kind: 'mixed',
          adapter_name: 'tbo_staging',
          mode: 'tbo_staging',
          capabilities: { fetch_inventory: true, replay_cache: true, hard_quota_guard: true, booking_handoff: false },
          credentials_configured: false,
          required_env_var_names: ['PRISM_ENABLE_LIVE_CONNECTORS', 'PRISM_TBO_STAGING_BASE_URL', 'PRISM_TBO_STAGING_API_KEY'],
          rate_limiter: { capacity: 10, tokens_available: 10 },
          circuit_breaker: { state: 'closed', consecutive_failures: 0, failure_threshold: 3 },
          freshness_state: 'replay_ready',
          last_verified_at: null,
          quota: {
            connector_id: 'tbo-staging-api',
            quota_window: '2026-12-04',
            calls_used: 3,
            calls_limit: 100,
            finale_reserve: 15,
            dev_budget: 85,
            dev_remaining: 82,
            total_remaining: 97,
            replay_hits: 27,
            blocked_calls: 0,
            calls_saved_pct: 90.0,
            replay_cache_entries: 2,
            replay_cache_raw_bytes: 204800,
            replay_cache_compressed_bytes: 28672,
          },
        },
      ],
    };

    const notices = [];
    request.mockImplementation((path, options) => {
      if (path === '/api/prism/connectors') return Promise.resolve(tboConnectors);
      if (path === '/api/prism/connectors/tbo-staging-api/replay-cache') {
        return Promise.resolve({
          connector_id: 'tbo-staging-api',
          count: 1,
          items: [
            {
              cache_key: 'ck-tbo-1',
              endpoint_name: 'hotel_search',
              http_status: 200,
              raw_bytes: 180000,
              compressed_bytes: 24000,
              compression_ratio: 7.5,
              recorded_at: '2026-12-04T12:00:00Z',
              is_expired: false,
              hit_count: 14,
              is_fixture_seed: true,
            },
          ],
        });
      }
      if (path === '/api/prism/quarantine') {
        return Promise.resolve({
          total: 1,
          status_counts: { open: 1, replayed: 0, dismissed: 0 },
          items: [
            {
              id: 77,
              run_id: 'run-tbo-stress',
              adapter_name: 'tbo_staging',
              kind: 'hotel',
              external_id: 'tbo70-bad-neg-1',
              reason_codes: ['NEGATIVE_PRICE'],
              messages: ['Negative fare (-4200 INR) rejected by strict ingestion validator.'],
              resolution_status: 'open',
            },
          ],
        });
      }
      if (path === '/api/prism/connectors/tbo-staging-api/sync' && options?.method === 'POST') {
        return Promise.resolve({
          connector_id: 'tbo-staging-api',
          status: 'ok',
          mode: options.body?.mode || 'shadow_fixture',
          source: 'shadow_fixture',
          freshness_state: 'verified_shadow_fixture',
          live_api_calls_used: 0,
          stress_summary: {
            hotel_suppliers: 70,
            valid_room_offers: 280,
            burj_khalifa_variants: 150,
            burj_khalifa_distinct_inclusion_buckets: 12,
            malformed_quarantine_traps: 4,
          },
          ingestion: { run_id: 'run-tbo-70', inserted: 430, quarantined: 4, catalogue_revision: 19 },
        });
      }
      if (path === '/api/prism/quarantine/77/replay' && options?.method === 'POST') {
        return Promise.resolve({
          quarantine_id: 77,
          replayed: true,
          resolution: { resolution_status: 'replayed', replayed_run_id: 'run-rep-77' },
          ingestion: { run_id: 'run-rep-77', counts: { inserted: 1, quarantined: 0 } },
        });
      }
      if (path === '/api/prism/quarantine/77/dismiss' && options?.method === 'POST') {
        return Promise.resolve({ id: 77, resolution_status: 'dismissed' });
      }
      return Promise.reject(new Error(`Unexpected request ${path}`));
    });

    const user = userEvent.setup();
    render(<SupplierConnectivityPanel onNotice={(msg) => notices.push(msg)} />);

    // Verify Quota Meter, Finale Reserve, Replay Cache table & Quarantine triage render
    expect(await screen.findByText(/Daily calls: 3\/100 \(3%\)/)).toBeTruthy();
    expect(screen.getByText(/Finale reserve locked: 15 calls/)).toBeTruthy();
    expect(screen.getByText(/Replay hits: 27 \(90% API calls saved\)/)).toBeTruthy();
    expect(await screen.findByText(/tbo70-bad-neg-1/)).toBeTruthy();
    expect(screen.getByText(/Negative fare \(-4200 INR\)/)).toBeTruthy();

    // Trigger 70-Supplier + 150 Burj Stress Fixture sync
    await user.click(screen.getByRole('button', { name: 'Seed 70-Supplier + 150 Burj Stress' }));
    expect(await screen.findByText(/70 hotel suppliers · 280 GDS room offers · 150 Burj Khalifa variants/)).toBeTruthy();

    // Trigger Dead-Letter Quarantine Replay
    await user.click(screen.getByRole('button', { name: 'Replay' }));
    expect(notices.some((n) => n.includes('replayed successfully into run run-rep-77'))).toBe(true);
  });
});
