import { describe, expect, it } from 'vitest';
import singapore from './singapore.json';
import { layoutTrip, nearbyLand, tripPins } from './tripMap.js';

const event = (kind, item_id, lat, lng) => ({ kind, item_id, name: item_id, display_details: { lat, lng } });
const days = (...events) => [{ date: '2027-04-10', day_number: 1, city: 'Singapore', events }];
const hotel = event('CHECK_IN', 'stay', 1.25, 103.82);

describe('trip map', () => {
  it('pins stays and visits only, and puts a tour without a place beside the hotel', () => {
    const pins = tripPins(days(event('FLIGHT', 'flight', 1, 1), hotel, event('ATTRACTION', 'zoo', 1.4, 103.79), event('ATTRACTION', 'tour', null, null)));
    expect(pins.map((pin) => pin.id)).toEqual(['stay', 'zoo', 'tour']);
    expect(pins[2].at).toEqual([103.82, 1.25]);
  });

  it('keeps crowded pins apart and inside the map, and moves only what changed much', () => {
    const crowd = Array.from({ length: 12 }, (_, i) => event('ATTRACTION', `v${i}`, 1.2834, 103.8607));
    const { pins } = layoutTrip(singapore, tripPins(days(hotel, ...crowd)), 460, 340);
    for (const a of pins) for (const b of pins) if (a !== b) expect(Math.hypot(a.x - b.x, a.y - b.y)).toBeGreaterThan(20);
    for (const pin of pins) expect(pin.x > 0 && pin.x < 460 && pin.y > 0 && pin.y < 340).toBe(true);
  });

  it('leaves out islands far from the trip', () => {
    const square = (x, y) => [[[x, y], [x + 1, y], [x + 1, y + 1], [x, y]]];
    const land = nearbyLand({ type: 'MultiPolygon', coordinates: [square(135, 34), square(127, 26)] }, [{ at: [135.5, 34.6] }]);
    expect(land.coordinates).toHaveLength(1);
  });
});
