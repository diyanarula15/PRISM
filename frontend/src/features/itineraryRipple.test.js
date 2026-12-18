import { describe, expect, it } from 'vitest';
import { itineraryChanges, rippleStep } from './itineraryRipple.js';

const visit = (id, start, extra = {}) => ({ kind: 'ATTRACTION', item_id: id, catalog_id: id, name: id, start, price_inr: 100, ...extra });
const trip = (total, ...days) => ({ total_inr: total, days: days.map((events, i) => ({ date: `2027-04-0${i + 1}`, events })) });
const hotel = { kind: 'CHECK_IN', item_id: 'stay:1', catalog_id: 'h-1', name: 'Hotel One' };

describe('itineraryChanges', () => {
  it('starts at an added attraction and spreads to the rows it moved', () => {
    const before = trip(1000, [hotel], [visit('a', '10:00'), visit('b', '14:00')]);
    const after = trip(1100, [hotel], [visit('a', '10:00'), visit('new', '12:00'), visit('b', '15:00')]);
    const ripple = itineraryChanges(before, after);
    expect(ripple).toMatchObject({ origin: { itemId: 'new' }, totalDelta: 100, removedDates: [] });
    expect(ripple.steps).toEqual({ 'ATTRACTION:new': 0, 'ATTRACTION:b': 1 });
    expect(rippleStep(ripple, hotel)).toBeUndefined();
  });

  it('starts at the swapped hotel even when the item id stays the same', () => {
    const after = trip(900, [{ ...hotel, catalog_id: 'h-2', name: 'Hotel Two' }]);
    expect(itineraryChanges(trip(1000, [hotel]), after)).toMatchObject({ origin: { itemId: 'stay:1' }, totalDelta: -100 });
  });

  it('starts at the day an attraction was removed from', () => {
    const before = trip(1000, [hotel], [visit('a', '10:00'), visit('b', '14:00')]);
    const ripple = itineraryChanges(before, trip(900, [hotel], [visit('b', '14:00')]));
    expect(ripple).toMatchObject({ origin: { date: '2027-04-02' }, removedDates: ['2027-04-02'] });
  });

  it('covers every row of a new itinerary and stays quiet when nothing changed', () => {
    const pkg = trip(1000, [hotel], [visit('a', '10:00')]);
    expect(itineraryChanges(null, pkg)).toEqual({
      origin: null, steps: { 'CHECK_IN:stay:1': 0, 'ATTRACTION:a': 1 }, removedDates: [], totalDelta: null,
    });
    expect(itineraryChanges(pkg, structuredClone(pkg))).toBeNull();
    expect(itineraryChanges(null, { id: 'x' })).toBeNull();
  });
});
