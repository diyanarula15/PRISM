import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { OperatorWorkspace } from './OperatorConsole.jsx';
import { SupplierComparison } from './PrismSupplier.jsx';
import { request } from '../../services/apiClient.js';

vi.mock('../../services/apiClient.js', () => ({ request: vi.fn() }));

const OVERVIEW = {
  catalogue_revision: 38,
  algorithm_version: 'prism-match-v3',
  authorization: { mode: 'demo_local', token_required: false, mutations_enabled: true, documentation: 'Local demo RBAC active.' },
  supported_date_range: { min_date: '2027-04-01', max_date: '2027-04-30', dataset_profile: 'full' },
  counts: {
    pending_reviews: 2,
    uncertain_hotels: 1,
    uncertain_rooms: 1,
    uncertain_experiences: 0,
    deferred_or_unresolved: 0,
    resolved_reviews: 0,
    quarantined_records: 1,
    locked_mappings: 0,
    itineraries_requiring_revalidation: 0,
  },
  data_quality: {
    missing_coordinates: 2,
    missing_address: 0,
    missing_room_attributes: 1,
    incomplete_experience_inclusions: 1,
  },
  recently_resolved: [],
  recent_quarantine: [
    {
      id: 1,
      run_id: 'run-1',
      kind: 'hotel',
      external_id: 'rev-case-quarantine-neg-price',
      supplier: 'BazaarStays Direct',
      disposition: 'quarantined',
      reason_codes: ['NEGATIVE_PRICE'],
      messages: ['base_price cannot be negative (-4500).'],
      created_at: '2027-04-01T00:00:00Z',
    },
  ],
};

const QUEUE_ITEMS = [
  {
    review_id: 'rev-h-lotus',
    entity_type: 'hotel',
    priority: 'high',
    status: 'pending',
    destination: 'Bali',
    left_record_id: 'rev-case-ubud-lotus-a',
    right_record_id: 'rev-case-ubud-lotus-b',
    left_summary: {
      offer_id: 'rev-case-ubud-lotus-a',
      supplier: 'AtlasBed Wholesale',
      name: 'Lotus Canopy Boutique Hotel',
      room_name: 'Deluxe King Garden',
      canonical_id: 'hotel-lotus-a',
    },
    right_summary: {
      offer_id: 'rev-case-ubud-lotus-b',
      supplier: 'BazaarStays Direct',
      name: 'Lotus Canopy Boutique Htl',
      room_name: 'Deluxe King Garden',
      canonical_id: 'hotel-lotus-b',
    },
    match_classification: 'distinct',
    decision_score: 0.4,
    reason_codes: ['NAME_AGREEMENT', 'GEO_DISTANCE_CONFLICT', 'STREET_NUMBER_CONFLICT'],
    contradiction_codes: ['GEO_DISTANCE_CONFLICT', 'STREET_NUMBER_CONFLICT'],
    review_reason: 'Similar property names blocked from auto-merge by street number and geo conflict.',
    expected_revision: 38,
  },
];

const REVIEW_DETAIL = {
  review_id: 'rev-h-lotus',
  entity_type: 'hotel',
  status: 'pending',
  priority: 'high',
  catalogue_revision: 38,
  expected_revision: 38,
  review_reason: 'Similar property names blocked from auto-merge by street number and geo conflict.',
  record_a: {
    offer_id: 'rev-case-ubud-lotus-a',
    external_id: 'atlas-lotus-a',
    supplier: 'AtlasBed Wholesale',
    canonical_id: 'hotel-lotus-a',
    name: 'Lotus Canopy Boutique Hotel',
    commercial: { total_price: 5400 },
    link: { locked_by_operator: false },
  },
  record_b: {
    offer_id: 'rev-case-ubud-lotus-b',
    external_id: 'bazaar-lotus-b',
    supplier: 'BazaarStays Direct',
    canonical_id: 'hotel-lotus-b',
    name: 'Lotus Canopy Boutique Htl',
    commercial: { total_price: 5800 },
    link: { locked_by_operator: false },
  },
  matching_evidence: {
    algorithm_version: 'prism-match-v3',
    proposed_classification: 'distinct',
    reason_codes: ['NAME_AGREEMENT', 'GEO_DISTANCE_CONFLICT', 'STREET_NUMBER_CONFLICT'],
    evidence: ['Property names match.', 'Map pins are 1.3 km apart.', 'Numbered street addresses differ.'],
    missing_attributes: [],
    field_comparisons: [
      { field: 'name', label: 'Property name', left: 'Lotus Canopy Boutique Hotel', right: 'Lotus Canopy Boutique Htl', state: 'match' },
      { field: 'address', label: 'Street address', left: '18 Jalan Raya Pengosekan, Ubud', right: '92 Jalan Raya Pengosekan, Ubud', state: 'conflict' },
      { field: 'coords', label: 'Coordinates', left: '-8.5234, 115.2632', right: '-8.5342, 115.2668', state: 'conflict' },
    ],
  },
  decision_history: [
    { decision_id: 'dec-1', decision_version: 1, decision_source: 'algorithm', classification: 'distinct', reviewer_id: null, decided_at: '2027-04-01T00:00:00Z' },
  ],
};

beforeEach(() => {
  request.mockReset();
});

afterEach(() => {
  cleanup();
});

describe('OperatorWorkspace & OperatorReviewDetail', () => {
  it('loads overview metrics and queue, inspects side-by-side detail, validates reason, and commits Keep Separate', async () => {
    const user = userEvent.setup();
    let resolved = false;
    request.mockImplementation((url, options = {}) => {
      if (url.startsWith('/api/prism/operator/overview')) {
        return Promise.resolve({
          ...OVERVIEW,
          catalogue_revision: resolved ? 39 : 38,
          counts: { ...OVERVIEW.counts, pending_reviews: resolved ? 1 : 2, resolved_reviews: resolved ? 1 : 0 },
        });
      }
      if (url.startsWith('/api/prism/match-review/rev-h-lotus/resolve')) {
        expect(options.method).toBe('POST');
        expect(options.headers['X-PRISM-Operator-Role']).toBe('inventory_operator');
        const body = typeof options.body === 'string' ? JSON.parse(options.body) : options.body;
        expect(body.action).toBe('keep_separate');
        expect(body.expected_revision).toBe(38);
        resolved = true;
        return Promise.resolve({
          review_id: 'rev-h-lotus',
          action: 'keep_separate',
          status: 'rejected',
          catalogue_revision: 39,
          audit_id: 101,
        });
      }
      if (url.startsWith('/api/prism/match-review/rev-h-lotus')) {
        return Promise.resolve(REVIEW_DETAIL);
      }
      if (url.startsWith('/api/prism/match-review')) {
        return Promise.resolve({
          catalogue_revision: resolved ? 39 : 38,
          total: resolved ? 0 : 1,
          limit: 10,
          offset: 0,
          items: resolved ? [] : QUEUE_ITEMS,
          available_filters: { destinations: ['Bali'], suppliers: ['AtlasBed Wholesale'], contradiction_types: ['GEO_DISTANCE_CONFLICT'] },
        });
      }
      return Promise.resolve({ items: [], total: 0 });
    });

    render(<OperatorWorkspace />);

    // Overview counts, quarantine disclosure, and queue row appear
    expect(await screen.findByText('Lotus Canopy Boutique Hotel')).toBeTruthy();
    expect(screen.getByText('Pending reviews')).toBeTruthy();
    expect(screen.getByText(/NEGATIVE_PRICE/)).toBeTruthy();

    // Open side-by-side review drawer
    await user.click(screen.getByRole('button', { name: 'Inspect' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('18 Jalan Raya Pengosekan, Ubud')).toBeTruthy();
    expect(within(dialog).getByText('92 Jalan Raya Pengosekan, Ubud')).toBeTruthy();
    expect(within(dialog).getAllByText('Conflict').length).toBeGreaterThanOrEqual(2);
    expect(within(dialog).getByText('STREET_NUMBER_CONFLICT')).toBeTruthy();

    // Click Keep separate -> confirmation bar appears; committing without reason triggers validation error
    await user.click(within(dialog).getByRole('button', { name: 'Keep separate' }));
    await user.click(within(dialog).getByRole('button', { name: /Confirm & commit/i }));
    const alertEl = await within(dialog).findByRole('alert');
    expect(alertEl.textContent).toMatch(/Enter a brief operator reason/i);

    // Fill reason and confirm -> POST succeeds and refreshes queue
    await user.type(within(dialog).getByRole('textbox', { name: /Decision reason/i }), 'Verified two separate Ubud buildings.');
    await user.click(within(dialog).getByRole('button', { name: /Confirm & commit/i }));

    await waitFor(() => {
      expect(screen.getByRole('status').textContent).toMatch(/catalogue rev #39/i);
    });
  });

  it('displays API error banner cleanly when overview fails', async () => {
    request.mockRejectedValue(new Error('Operator service unavailable'));
    render(<OperatorWorkspace />);
    const alertEl = await screen.findByRole('alert');
    expect(alertEl.textContent).toMatch(/Operator service unavailable/i);
  });
});

describe('PrismSupplier X-Ray explainability and price reconciliation', () => {
  it('renders reconciled tax-inclusive price formula, traveler match summary, and Experience Fingerprint', () => {
    const hotelGroup = {
      id: 'hotel-1',
      name: 'Ubud Teak Boutique Hotel',
      confidence: 0.96,
      algorithm_version: 'prism-match-v3',
      traveler_explanation: 'Same property: property name, street address, and map coordinates agree across 2 supplier offers.',
      reason_codes: ['NAME_AGREEMENT', 'ADDRESS_AGREEMENT', 'GEO_PROXIMITY'],
      evidence: ['Matching address and map coordinates'],
      offers: [
        {
          id: 'h-offer-1',
          supplier: 'AtlasBed',
          name: 'Ubud Teak Boutique Hotel',
          canonical_name: 'Ubud Teak Boutique Hotel',
          room_group_id: 'rg-1',
          room: { name: 'Deluxe King', bed: 'king', occupancy: 2 },
          base_price: 4500,
          taxes: 480,
          mandatory_fees: 220,
          discount_amount: 200,
          total_price: 4520,
          tax_inclusive: true,
          stay_total_per_room: 13561,
          dated_nights: 3,
          price_varies_by_night: true,
          trust_score: 0.87,
          trust_sample_size: 140,
          quoted_at: '2027-04-01T00:00:00Z',
          expires_at: '2027-04-20T00:00:00Z',
          is_recommended: true,
          is_lowest_price: true,
          meal: 'Breakfast included',
          refundable: true,
          cancellation: 'Free cancellation',
          payment: 'Pay at property',
          available: true,
          score: 91.5,
        },
      ],
    };
    const expGroup = {
      id: 'exp-1',
      name: 'Tirta Empul Guided Sacred Spring Walk',
      confidence: 0.88,
      algorithm_version: 'prism-match-v3',
      traveler_explanation: 'Same attraction with inclusion differences clearly separated.',
      evidence: ['Same attraction'],
      offers: [
        { id: 'e-1', supplier: 'Kaleido', name: 'Tirta Empul Guided Walk', total_price: 1900, guide: true, transfers: false, duration_minutes: 180, available: true },
        { id: 'e-2', supplier: 'Meridian', name: 'Tirta Empul Sacred Spring Visit', total_price: 2100, guide: true, transfers: null, duration_minutes: 180, available: true },
      ],
      relations: [
        {
          offer_id: 'e-2',
          classification: 'insufficient_evidence',
          evidence: ['Hotel transfers are unspecified in one listing.'],
          fingerprint: {
            result_label: 'Uncertain — missing inclusions',
            shared: ['Attraction: Tirta Empul Temple', 'Guided tour'],
            different: [],
            unknown: ['Hotel transfers'],
            commercial_differences: ['Price differs by ₹200'],
          },
        },
      ],
    };
    const plan = {
      selection: { hotel_offer_id: 'h-offer-1', experience_offer_ids: ['e-1'], locked_offer_ids: [] },
      hotel: hotelGroup.offers[0],
      experiences: [expGroup.offers[0]],
    };

    const { rerender } = render(
      <SupplierComparison kind="hotel" group={hotelGroup} plan={plan} preview={vi.fn()} />
    );
    expect(screen.getByText(/Same property: property name, street address/i)).toBeTruthy();
    expect(screen.getByText(/Totals reconcile Base \+ Taxes \+ Mandatory fees − Discount/i)).toBeTruthy();
    expect(screen.getByText('NAME_AGREEMENT')).toBeTruthy();
    expect(screen.getByText('Recommended')).toBeTruthy();
    expect(screen.getByText('Lowest price')).toBeTruthy();
    expect(screen.getByText(/included in base/i)).toBeTruthy();
    expect(screen.getByText(/Exact stay total: ₹13,561/i)).toBeTruthy();
    expect(screen.getByText(/87% \(n=140\)/)).toBeTruthy();
    expect(screen.getByText('Offer rank score')).toBeTruthy();

    rerender(
      <SupplierComparison kind="experience" group={expGroup} plan={plan} replaceOfferId="e-1" preview={vi.fn()} />
    );
    expect(screen.getByText('Uncertain — missing inclusions')).toBeTruthy();
    expect(screen.getByText(/Attraction: Tirta Empul Temple/i)).toBeTruthy();
    expect(screen.getAllByText(/Hotel transfers/i).length).toBeGreaterThanOrEqual(1);
  });
});
