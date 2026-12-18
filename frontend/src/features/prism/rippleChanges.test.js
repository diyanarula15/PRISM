import { describe, expect, it } from 'vitest';
import { buildRippleChangeSet } from './rippleChanges.js';

const preferences = { adults: 3, days: 4, budget: 24000 };

function planFixture() {
  return {
    id: 'selected-plan',
    hotel: {
      id: 'stay-direct', name: 'Teak Hotel', supplier: 'Direct', total_price: 3000, mandatory_fees: 100,
      room: { name: 'Garden King', occupancy: 2, amenities: ['Garden view', 'Wi-Fi'] },
      available: true, refundable: true, cancellation: 'Free cancellation', payment: 'Pay at property',
    },
    experiences: [
      { id: 'temple-direct', name: 'Temple visit', total_price: 500, mandatory_fees: 20, available: true },
      { id: 'garden-direct', name: 'Garden visit', total_price: 300, mandatory_fees: 0, available: true },
    ],
    selection: {
      hotel_offer_id: 'stay-direct', experience_offer_ids: ['temple-direct', 'garden-direct'], locked_offer_ids: [],
    },
    schedule: [
      {
        day: 1, date: '2027-04-10', events: [
          { offer_id: 'temple-direct', name: 'Temple visit', start_minute: 540, end_minute: 600, travel_minutes: 20, transport_cost: 300 },
          { offer_id: 'garden-direct', name: 'Garden visit', start_minute: 690, end_minute: 750, travel_minutes: 16, transport_cost: 200 },
        ],
      },
      { day: 2, date: '2027-04-11', events: [] },
    ],
    metrics: { accommodation: 18000, activities: 2400, transport: 500, total: 20900, travel_minutes: 36, fit_score: 70 },
    feasible: true,
    violations: [],
  };
}

describe('buildRippleChangeSet', () => {
  it('ignores non-itinerary metadata and matches offers and schedule days by ID', () => {
    const before = planFixture();
    const after = planFixture();
    after.id = 'recomputed-plan';
    after.label = 'Alternative Plan';
    after.selection.locked_offer_ids.push('stay-direct');
    after.selection.experience_offer_ids.reverse();
    after.experiences.reverse();
    after.schedule.reverse();
    after.hotel.room.amenities.reverse();
    const untouchedAfter = structuredClone(after);

    expect(buildRippleChangeSet(before, after, preferences)).toEqual({
      changes: [], metrics: {}, hotelChanged: false, activityIds: [], affectedCount: 0,
      summary: 'No itinerary changes.',
    });
    expect(after).toEqual(untouchedAfter);
  });

  it('detects a different hotel rate and room as one visible change when prices match', () => {
    const before = planFixture();
    const after = planFixture();
    after.hotel.id = 'stay-saver';
    after.selection.hotel_offer_id = 'stay-saver';
    after.hotel.room.name = 'Garden Twin';
    after.hotel.cancellation = 'Non-refundable';
    after.hotel.refundable = false;

    const result = buildRippleChangeSet(before, after, preferences);

    expect(result).toMatchObject({ hotelChanged: true, activityIds: [], metrics: {}, affectedCount: 1 });
    expect(result.changes).toEqual(expect.arrayContaining([
      expect.objectContaining({
        key: 'hotel:offer', category: 'hotel', previousValue: 'stay-direct', nextValue: 'stay-saver',
        affectedEntityIds: ['stay-direct', 'stay-saver'],
      }),
      expect.objectContaining({ key: 'hotel:room', nextValue: expect.objectContaining({ name: 'Garden Twin' }) }),
      expect.objectContaining({ key: 'hotel:cancellation', nextValue: 'Non-refundable' }),
      expect.objectContaining({ key: 'hotel:refundable', severity: 'warning' }),
    ]));
  });

  it('detects replacement offers by stable IDs without shifting retained visits', () => {
    const before = planFixture();
    const after = planFixture();
    after.experiences[0].id = 'temple-reseller';
    after.selection.experience_offer_ids[0] = 'temple-reseller';
    after.schedule[0].events[0].offer_id = 'temple-reseller';

    const result = buildRippleChangeSet(before, after, preferences);

    expect(result).toMatchObject({ hotelChanged: false, activityIds: ['temple-direct', 'temple-reseller'], metrics: {}, affectedCount: 2 });
    expect(result.changes).toEqual([
      expect.objectContaining({ key: 'activity:temple-direct:inclusion', previousValue: 'Temple visit', nextValue: null }),
      expect.objectContaining({ key: 'activity:temple-reseller:inclusion', previousValue: null, nextValue: 'Temple visit' }),
    ]);
  });

  it('detects reordered visits that keep the same day and times', () => {
    const before = planFixture();
    const after = planFixture();
    after.schedule[0].events.reverse();

    const result = buildRippleChangeSet(before, after);

    expect(result.activityIds).toEqual(['garden-direct', 'temple-direct']);
    expect(result.affectedCount).toBe(2);
    expect(result.changes.map(({ key }) => key)).toEqual(['activity:garden-direct:order', 'activity:temple-direct:order']);
  });

  it('detects changed inclusions on the same offer and ignores list order', () => {
    const before = planFixture();
    Object.assign(before.experiences[0], {
      guide: false, access: 'Standard', duration_minutes: 60,
      equipment: ['Sarong', 'Hat'], included_attractions: ['Temple', 'Garden'],
    });
    const after = structuredClone(before);
    Object.assign(after.experiences[0], {
      guide: true, access: 'Priority', duration_minutes: 65,
    });
    after.experiences[0].equipment.reverse();
    after.experiences[0].included_attractions.reverse();

    const result = buildRippleChangeSet(before, after);

    expect(result.activityIds).toEqual(['temple-direct']);
    expect(result.affectedCount).toBe(1);
    expect(result.changes.map(({ key }) => key)).toEqual([
      'activity:temple-direct:guide', 'activity:temple-direct:access', 'activity:temple-direct:duration_minutes',
    ]);
  });

  it('preserves null before and after values and emits no delta across missing data', () => {
    const before = planFixture();
    const after = planFixture();
    Object.assign(before.metrics, { accommodation: null, total: null, fit_score: null, mandatory_fees: 0 });
    Object.assign(after.metrics, { accommodation: null, total: 0, fit_score: 0, mandatory_fees: null });

    const { metrics, affectedCount } = buildRippleChangeSet(before, after, preferences);

    expect(metrics.accommodation).toBeUndefined();
    expect(metrics.total).toMatchObject({ previousValue: null, nextValue: 0, direction: 'changed' });
    expect(metrics.fit_score).toMatchObject({ previousValue: null, nextValue: 0, direction: 'changed' });
    expect(metrics.budget_remaining).toMatchObject({ previousValue: null, nextValue: 24000, direction: 'changed' });
    expect(metrics.mandatory_fees).toMatchObject({ previousValue: 0, nextValue: null, direction: 'changed' });
    for (const change of Object.values(metrics)) expect(change).not.toHaveProperty('delta');
    // total and budget_remaining are one mirrored price change (AC-19.05).
    expect(affectedCount).toBe(3);
  });

  it('reports one-minute and hundredth-point changes while ignoring score noise', () => {
    const before = planFixture();
    const after = planFixture();
    const [visit] = after.schedule[0].events.splice(0, 1);
    after.schedule[1].events.push({
      ...visit, start_minute: 541, end_minute: 601, travel_minutes: 21, transport_cost: 305,
    });
    after.experiences[0].available = false;
    after.experiences[0].total_price += 1;
    after.metrics.travel_minutes += 1;
    after.metrics.fit_score += 0.01;

    const result = buildRippleChangeSet(before, after);

    expect(result.metrics.travel_minutes).toMatchObject({ category: 'transport', delta: 1, direction: 'increase', severity: 'warning' });
    expect(result.metrics.fit_score).toMatchObject({ category: 'score', delta: 0.01, direction: 'increase', severity: 'positive' });
    expect(result.activityIds).toEqual(['temple-direct']);
    expect(result.affectedCount).toBe(3);
    expect(result.summary).toContain('Travel time rises by 1m');
    expect(result.summary).toContain('Preference fit rises by 0.01 pts');
    const activityChanges = result.changes.filter(({ affectedEntityIds }) => affectedEntityIds.includes('temple-direct'));
    expect(activityChanges).toEqual(expect.arrayContaining([
      expect.objectContaining({ key: 'activity:temple-direct:day', previousValue: 1, nextValue: 2 }),
      expect.objectContaining({ key: 'activity:temple-direct:start_minute', delta: 1 }),
      expect.objectContaining({ key: 'activity:temple-direct:end_minute', delta: 1 }),
      expect.objectContaining({ key: 'activity:temple-direct:travel_minutes', delta: 1 }),
      expect.objectContaining({ key: 'activity:temple-direct:transport_cost', delta: 5 }),
      expect.objectContaining({ key: 'activity:temple-direct:total_price', delta: 1 }),
      expect.objectContaining({ key: 'activity:temple-direct:available', severity: 'warning' }),
    ]));

    after.metrics.fit_score = 70.009;
    expect(buildRippleChangeSet(before, after).metrics.fit_score).toBeUndefined();
  });

  it('derives party-sized fees with the planner units and reports no extra trip cost', () => {
    const before = planFixture();
    const after = planFixture();
    before.metrics.mandatory_fees = 660;
    after.metrics.mandatory_fees = 735;
    after.hotel.mandatory_fees += 10;
    after.experiences[0].mandatory_fees += 5;

    const result = buildRippleChangeSet(before, after, preferences);

    expect(result.metrics).toEqual({
      mandatory_fees: expect.objectContaining({ previousValue: 660, nextValue: 735, delta: 75 }),
    });
    expect(result).toMatchObject({ hotelChanged: true, activityIds: ['temple-direct'], affectedCount: 3 });
  });

  it('summarizes savings and added travel using whole-rupee deltas', () => {
    const before = planFixture();
    const after = planFixture();
    Object.assign(after.metrics, { accommodation: 17100, transport: 650, total: 20150, travel_minutes: 42 });

    const result = buildRippleChangeSet(before, after, preferences);

    expect(result.metrics.total).toMatchObject({ previousValue: 20900, nextValue: 20150, delta: -750, severity: 'positive' });
    expect(result.metrics.transport).toMatchObject({ category: 'transport', delta: 150, severity: 'warning' });
    expect(result.metrics.budget_remaining).toMatchObject({ previousValue: 3100, nextValue: 3850, delta: 750 });
    expect(result.summary).toMatch(/^Trip total drops by ₹750 · Travel time rises by 6m/);
  });

  it('counts feasibility once and treats reordered violations as the same conflicts', () => {
    const before = planFixture();
    const after = planFixture();
    after.feasible = false;
    after.violations = ['Temple visit cannot fit on day 1.', 'This offer is unavailable.'];

    const result = buildRippleChangeSet(before, after);

    expect(result.affectedCount).toBe(1);
    expect(result.summary).toContain('The updated plan has conflicts');
    expect(result.changes).toEqual([
      expect.objectContaining({ key: 'feasible', previousValue: true, nextValue: false, severity: 'warning' }),
      expect.objectContaining({ key: 'violations', previousValue: [], nextValue: after.violations, severity: 'warning' }),
    ]);
    const reordered = { ...after, violations: [after.violations[1], ...after.violations] };
    expect(buildRippleChangeSet(after, reordered).affectedCount).toBe(0);
    expect(buildRippleChangeSet(after, before)).toMatchObject({ affectedCount: 1, summary: 'The updated plan is feasible.' });
  });
});
