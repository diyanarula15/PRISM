import { describe, expect, it, vi } from 'vitest';
import { getPrismGroupOffers, rehydrateRecommended } from './prismApi.js';

it('keeps cleared interests and every required amenity in the X-Ray request', async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({}) });
  vi.stubGlobal('fetch', fetch);
  try {
    await getPrismGroupOffers('teak', { preferences: { interests: [], required_amenities: ['pool', 'wi-fi'] } });
    await getPrismGroupOffers('teak');
    const [cleared, defaults] = fetch.mock.calls.map(([url]) => new URL(url).searchParams);
    expect(cleared.get('interests')).toBe('[]');
    expect(cleared.get('required_amenities')).toBe('pool,wi-fi');
    expect(defaults.has('interests')).toBe(false);
  } finally {
    vi.unstubAllGlobals();
  }
});

const full = { id: 'p2', label: 'Balanced', metrics: { total: 100 }, schedule: [{ day: 1 }], feasible: true };

describe('rehydrateRecommended', () => {
  it('replaces the compact summary (which now carries metrics) with the full plan', () => {
    const data = {
      recommended_plan_id: 'p2',
      plans: [{ id: 'p1', schedule: [] }, full],
      recommended: { id: 'p2', metrics: { total: 100 }, feasible: true, ref: 'plans' },
    };
    expect(rehydrateRecommended(data).recommended).toBe(full);
  });

  it('leaves a full recommended plan and responses without recommended_plan_id alone', () => {
    const data = { recommended_plan_id: 'p2', plans: [full], recommended: full };
    expect(rehydrateRecommended(data)).toBe(data);
    const plain = { plans: [full], recommended: null };
    expect(rehydrateRecommended(plain)).toBe(plain);
  });
});
